/* element {"kind":"led","title":"Light","group":"Displays","about":"An LED, a lamp, a relay: lit when its value is above nothing, dimmer for a smaller share.",
 "size":[3,3],"least":[1,2],
 "bind":{"light":{"way":"out","takes":["number","level","switch"],"label":"What lights it"}},
 "props":{"colour":{"type":"colour","default":"#ff3b30","label":"Colour"},"max":{"type":"number","default":null,"label":"Full at"}},
 "fits":{"led":10,"relay":5,"load":4}} */
Bench.element("led", {
  draw(body, me) {
    const { s, clamp } = Bench, w = me.wire("light"), { max } = me.range("light"), full = me.props.max ?? (w.is.max === 1 || w.is.max == null ? 1 : max), id = `g${me.cfg.id}`;
    const glow = s("circle", { cx: 50, cy: 50, r: 48, fill: `url(#${id})` }), lens = s("circle", { cx: 50, cy: 50, r: 24, fill: me.props.colour });
    body.append(s("svg", { viewBox: "0 0 100 100", role: "img", "aria-label": me.cfg.title }, s("defs", {}, s("radialGradient", { id }, s("stop", { offset: .4, "stop-color": me.props.colour, "stop-opacity": .85 }), s("stop", { offset: 1, "stop-color": me.props.colour, "stop-opacity": 0 }))),
      glow, s("circle", { cx: 50, cy: 50, r: 28, fill: "#2a3032" }), s("circle", { cx: 50, cy: 50, r: 24, fill: "#101415" }), lens, s("ellipse", { cx: 43, cy: 40, rx: 9, ry: 6, fill: "#fff", opacity: .35 })));
    return { show() { const v = clamp((+me.last(w.to) || 0) / (full || 1), 0, 1), b = v ? .35 + .65 * Math.sqrt(v) : 0; glow.setAttribute("opacity", b); lens.setAttribute("opacity", .22 + .78 * b); } };
  },
});
