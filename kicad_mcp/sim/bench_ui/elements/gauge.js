/* element {"kind":"gauge","title":"Gauge","group":"Displays","about":"A needle over a scale, for a number that has a range.",
 "size":[5,4],"least":[3,3],
 "bind":{"value":{"way":"out","takes":["number"],"label":"What it shows"}},
 "props":{"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"unit":{"type":"text","default":null,"label":"Unit"},"warn":{"type":"number","default":null,"label":"Red from"},"colour":{"type":"colour","default":"#d9480f","label":"Needle"}},
 "fits":{"pwm":10}} */
Bench.element("gauge", {
  draw(body, me) {
    const { s, arc, turn, figure, clamp } = Bench, w = me.wire("value"), { min, max, unit } = me.range(), A = 62, C = [100, 104], R = 84;
    const deg = (v) => -A + 2 * A * clamp((v - min) / (max - min || 1), -.03, 1.03);
    const marks = Array.from({ length: 21 }, (_, i) => { const a = -A + 2 * A * i / 20, big = i % 5 === 0, [x1, y1] = turn(...C, R, a), [x2, y2] = turn(...C, R - (big ? 13 : 7), a); return s("line", { x1, y1, x2, y2, stroke: "var(--ink)", "stroke-width": big ? 2 : 1 }); });
    const names = Array.from({ length: 5 }, (_, i) => { const [x, y] = turn(...C, R - 24, -A + 2 * A * i / 4); return s("text", { x, y: y + 4, "text-anchor": "middle", "font-size": 11, fill: "var(--ink)", text: figure(+(min + (max - min) * i / 4).toPrecision(4)) }); });
    const needle = s("line", { x1: C[0], y1: C[1], x2: C[0], y2: C[1] - R + 6, stroke: me.props.colour, "stroke-width": 3, "stroke-linecap": "round" });
    const text = s("text", { x: 100, y: 84, "text-anchor": "middle", "font-size": 17, "font-weight": 650, fill: "var(--ink)", class: "num" });
    body.append(s("svg", { viewBox: "14 14 172 100", role: "img", "aria-label": me.cfg.title }, me.props.warn != null ? s("path", { d: arc(...C, R - 3, deg(me.props.warn), A), stroke: "#d9483b", "stroke-width": 6, fill: "none" }) : null, marks, names, needle, s("circle", { cx: C[0], cy: C[1], r: 8, fill: "var(--ink)" }), text));
    return { show() { const v = me.last(w.to); text.textContent = figure(v, unit); needle.setAttribute("transform", `rotate(${v == null ? -A - 2 : deg(v)} ${C[0]} ${C[1]})`); } };
  },
});
