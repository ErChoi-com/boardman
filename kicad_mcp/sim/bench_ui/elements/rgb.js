/* element {"kind":"rgb","title":"RGB light","group":"Displays","about":"Three colours mixed into one light.",
 "size":[3,3],"least":[2,2],
 "bind":{"red":{"way":"out","takes":["number","level"]},"green":{"way":"out","takes":["number","level"]},"blue":{"way":"out","takes":["number","level"]}},
 "props":{"max":{"type":"number","default":1,"label":"Full at"}},
 "fits":{"rgb":10}} */
Bench.element("rgb", {
  draw(body, me) {
    const { s, clamp } = Bench, to = ["red", "green", "blue"].map((c) => me.wire(c)?.to), lens = s("circle", { cx: 50, cy: 50, r: 30 });
    body.append(s("svg", { viewBox: "0 0 100 100", role: "img", "aria-label": me.cfg.title }, s("circle", { cx: 50, cy: 50, r: 36, fill: "#2a3032" }), lens, s("ellipse", { cx: 41, cy: 38, rx: 10, ry: 7, fill: "#fff", opacity: .3 })));
    return { show() {
      const c = to.map((t) => clamp((+me.last(t) || 0) / (me.props.max || 1), 0, 1)), most = Math.max(...c);
      lens.setAttribute("fill", most ? `rgb(${c.map((v) => Math.round(255 * v ** .6)).join(" ")})` : "#14191a");
    } };
  },
});
