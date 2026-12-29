/* element {"kind":"motor","title":"Motor","group":"Displays","about":"Turns as fast as it is driven. In the circuit it can show its real current too.",
 "size":[4,4],"least":[3,3],
 "bind":{"drive":{"way":"out","takes":["number"],"label":"Drive"},"current":{"way":"out","takes":["number"],"optional":true,"label":"Current"}},
 "props":{"turns":{"type":"number","default":2,"label":"Turns a second on the page at full drive"},"max":{"type":"number","default":null,"label":"Full at"},"colour":{"type":"colour","default":"#d9480f","label":"Mark"}},
 "fits":{"motor":10}} */
Bench.element("motor", {
  draw(body, me) {
    const { s, figure } = Bench, w = me.wire("drive"), amps = me.wire("current"), full = me.props.max ?? w.is.max ?? 1;
    const rotor = s("g", {}, s("circle", { cx: 60, cy: 52, r: 32, fill: "#c7cbca", stroke: "#8d9492", "stroke-width": 2 }), s("path", { d: "M60 24V80M32 52H88", stroke: "#8d9492", "stroke-width": 3 }), s("circle", { cx: 60, cy: 29, r: 4, fill: me.props.colour }), s("circle", { cx: 60, cy: 52, r: 5, fill: "#2a3032" }));
    const text = s("text", { x: 60, y: 110, "text-anchor": "middle", "font-size": 13, "font-weight": 600, fill: "var(--ink)", class: "num" });
    body.append(s("svg", { viewBox: "0 6 120 110", role: "img", "aria-label": me.cfg.title }, s("rect", { x: 16, y: 10, width: 88, height: 84, rx: 12, fill: "#59635f" }), s("circle", { cx: 60, cy: 52, r: 37, fill: "#2a3032" }), rotor, text));
    let a = 0, was = 0, share = 0, on = true;
    const still = matchMedia("(prefers-reduced-motion:reduce)").matches;
    const spin = (now) => { if (!on) return; if (share && was && (me.running() || me.mode() === "circuit") && !still) { a = (a + (now - was) * .36 * share * me.props.turns) % 360; rotor.setAttribute("transform", `rotate(${a} 60 52)`); } was = now; requestAnimationFrame(spin); };
    requestAnimationFrame(spin);
    return { show() { share = Math.min(Math.abs(me.last(w.to) || 0) / full, 1); const i = amps && me.last(amps.to); text.textContent = `${Math.round(share * 100)}%` + (i != null ? ` · ${figure(i, "A")}` : ""); }, gone() { on = false; } };
  },
});
