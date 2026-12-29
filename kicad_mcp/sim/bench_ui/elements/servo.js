/* element {"kind":"servo","title":"Servo","group":"Displays","about":"Where a servo's horn stands for the pulse it gets: 1 ms to 2 ms is a quarter turn for most.",
 "size":[4,4],"least":[3,3],
 "bind":{"pulse":{"way":"out","takes":["number"],"label":"Pulse (microseconds)"}},
 "props":{"min":{"type":"number","default":1000,"label":"Pulse at one end, us"},"max":{"type":"number","default":2000,"label":"Pulse at the other, us"},"turn":{"type":"number","default":90,"label":"Degrees between"},"colour":{"type":"colour","default":"#f4f2ea","label":"Horn"}},
 "fits":{"servo":10}} */
Bench.element("servo", {
  draw(body, me) {
    const { s } = Bench, w = me.wire("pulse"), p = me.props;
    const horn = s("g", {}, s("path", { d: "M52 56L56 14a4 4 0 0 1 8 0L68 56a8 8 0 0 1-16 0Z", fill: p.colour, stroke: "#8d9492" }), s("circle", { cx: 60, cy: 56, r: 4, fill: "#59635f" }));
    const text = s("text", { x: 60, y: 112, "text-anchor": "middle", "font-size": 13, "font-weight": 600, fill: "var(--ink)", class: "num" });
    body.append(s("svg", { viewBox: "0 6 120 110", role: "img", "aria-label": me.cfg.title }, s("rect", { x: 26, y: 38, width: 68, height: 56, rx: 5, fill: "#2456a6" }), s("rect", { x: 14, y: 62, width: 92, height: 9, rx: 3, fill: "#1b4584" }), horn, text));
    return { show() { const us = me.last(w.to), ok = us > 0; const a = ok ? Math.min(Math.max((us - p.min) / (p.max - p.min || 1), -.25), 1.25) * p.turn - p.turn / 2 : 0; horn.setAttribute("transform", `rotate(${a} 60 56)`); text.textContent = ok ? `${Math.round(a)}° · ${Math.round(us)} µs` : "no pulse"; } };
  },
});
