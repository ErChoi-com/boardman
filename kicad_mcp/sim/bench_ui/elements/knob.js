/* element {"kind":"knob","title":"Knob","group":"Inputs","about":"A dial to turn, for a potentiometer, a voltage or a variable. Drag round it, or up and down with the arrow keys.",
 "size":[4,4],"least":[3,3],
 "bind":{"value":{"way":"in","takes":["number"],"label":"What it sets"}},
 "props":{"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"unit":{"type":"text","default":null,"label":"Unit"},"colour":{"type":"colour","default":"#2c3335","label":"Knob"}},
 "fits":{"pot":10}} */
Bench.element("knob", {
  draw(body, me) {
    const { s, figure, clamp, arc, turn } = Bench, w = me.wire("value"), { min, max, unit } = me.range(), A = 135;
    const way = s("path", { fill: "none", stroke: "var(--hot)", "stroke-width": 5, "stroke-linecap": "round" });
    const mark = s("line", { x1: 60, y1: 26, x2: 60, y2: 42, stroke: "#fff", "stroke-width": 4, "stroke-linecap": "round" });
    const dial = s("g", { "pointer-events": "none" }, s("circle", { cx: 60, cy: 60, r: 38, fill: me.props.colour }), mark);
    const text = s("text", { x: 60, y: 118, "text-anchor": "middle", "font-size": 14, "font-weight": 600, fill: "var(--ink)", class: "num", text: "–" });
    const node = s("g", { tabindex: 0, role: "slider", "aria-label": me.cfg.title, "aria-valuemin": min, "aria-valuemax": max }, s("circle", { cx: 60, cy: 60, r: 56, fill: "transparent" }),
      s("path", { d: arc(60, 60, 48, -A, A), fill: "none", stroke: "var(--well)", "stroke-width": 5, "stroke-linecap": "round" }), way, dial);
    let value = min, mine = 0;
    const paint = () => {
      const a = -A + 2 * A * clamp((value - min) / (max - min || 1), 0, 1);
      dial.setAttribute("transform", `rotate(${a} 60 60)`); way.setAttribute("d", a > -A + .5 ? arc(60, 60, 48, -A, a) : "");
      text.textContent = figure(value, unit); node.setAttribute("aria-valuenow", value);
    };
    const set = (v) => { value = +clamp(v, min, max).toPrecision(5); mine = Date.now(); me.send(w.to, value); paint(); };
    const svg = s("svg", { viewBox: "0 0 120 122" }, node, text);
    me.drag(node, (x, y, bw, bh) => { const a = Math.atan2(x - bw / 2, bh / 2 - y) * 180 / Math.PI; if (Math.abs(a) > 170) return; set(min + (clamp(a, -A, A) + A) / (2 * A) * (max - min)); });
    node.addEventListener("keydown", (e) => { const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 10, PageDown: -10 }[e.key]; if (d) { e.preventDefault(); set(value + d * (max - min) / 100); } });
    body.append(svg);
    return { show() { const v = me.last(w.to); if (v == null || node.dataset.dragged || Date.now() - mine < 500) return; value = v; paint(); } };
  },
});
