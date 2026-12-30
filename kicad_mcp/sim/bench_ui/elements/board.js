/* element {"kind":"board","title":"Board","group":"Tools","about":"The board as it is drawn, with its buttons, sticks, lights and motors in their places, to work right there.",
 "size":[13,8],"least":[5,4],"whole":"board","bind":{},"props":{"names":{"type":"bool","default":true,"label":"Names on the buttons"}},
 "fits":{"board":10}} */
Bench.element("board", {
  bare: true,
  draw(body, me) {
    const { s, h, clamp } = Bench, plan = me.plan, pic = plan.picture;
    if (!pic) { body.append(h("div", { class: "nothing", text: plan.picture_error || "This project has no board layout to draw yet." })); return {}; }
    const part = (ref) => pic.parts[ref], size = (p) => clamp(Math.max(p.w, p.h) * .55, 2.4, 6), svg = s("svg", { viewBox: `0 0 ${pic.width} ${pic.height}` }), painters = [];
    const LIGHTS = { red: "#ff3b30", green: "#34c759", blue: "#2f7bff", yellow: "#ffd60a", orange: "#ff9f0a", white: "#ffffff", amber: "#ffb000", pink: "#ff6fb5", purple: "#b36bff", cyan: "#30d5e8" };
    const label = (x, y, text, k = 2.2) => s("text", { x, y, "text-anchor": "middle", "font-size": k, "font-weight": 700, fill: "#fff", stroke: "#000c", "stroke-width": .5, "paint-order": "stroke", "pointer-events": "none", text });
    svg.append(s("image", { href: me.url("/board.svg"), width: pic.width, height: pic.height }));
    const key = (id, name, x, y, r) => {
      const ring = s("circle", { cx: x, cy: y, r, fill: "transparent", stroke: "#8fc7f5", "stroke-width": .4 }), node = s("g", { "aria-label": name }, s("circle", { cx: x, cy: y, r: r + 1.2, fill: "transparent" }), ring, me.props.names ? label(x, y + .75, name) : null);
      const press = me.press(node, `button:${id}`);
      painters.push(() => { const on = me.last(`button:${id}`); press.show(on); ring.setAttribute("fill", on ? "#d9480fcc" : "transparent"); });
      svg.append(node);
    };
    const sticks = new Set(plan.sticks.map((x) => x.part));
    for (const l of [...plan.leds, ...plan.rail_leds.map((r) => ({ ...r, id: r.ref }))]) {
      const p = part(l.ref); if (!p) continue;
      const c = LIGHTS[l.colour] || LIGHTS.yellow, id = `b${me.cfg.id}-${l.id}`, glow = s("circle", { cx: p.cx, cy: p.cy, r: 4.4, fill: `url(#${id})`, "pointer-events": "none" });
      svg.append(s("defs", {}, s("radialGradient", { id }, s("stop", { offset: 0, "stop-color": "#fff" }), s("stop", { offset: .25, "stop-color": c, "stop-opacity": .95 }), s("stop", { offset: 1, "stop-color": c, "stop-opacity": 0 }))), glow);
      painters.push(() => glow.setAttribute("opacity", Math.sqrt(me.last(`led:${l.id}`) || 0)));
    }
    for (const b of plan.buttons) { const p = part(b.ref); if (p && p.side === "top" && !sticks.has(b.ref)) key(b.id, b.label && b.label.length <= 8 ? b.label : b.ref, p.cx, p.cy, size(p)); }
    for (const m of plan.loads) {
      const p = part(m.ref); if (!p) continue;
      const text = label(p.cx, p.cy - 4.4, ""), disc = s("circle", { cx: p.cx, cy: p.cy, r: 3.6, fill: "#1d2224d9", stroke: "#c7cbca", "stroke-width": .4 });
      svg.append(s("g", { "pointer-events": "none" }, disc, label(p.cx, p.cy + .7, m.kind === "motor" ? "M" : m.ref), text));
      painters.push(() => { const v = me.last(`load:${m.ref}`) || 0; text.textContent = v > .005 ? `${Math.round(v * 100)}%` : ""; disc.setAttribute("stroke", v > .005 ? "#d9480f" : "#c7cbca"); });
    }
    for (const st of plan.sticks) {
      const p = part(st.part); if (!p) continue;
      const R = Math.min(p.w, p.h) * .32, cap = s("circle", { r: R * .55, fill: "#2c3335", stroke: "#e9e4d8", "stroke-width": .5, "pointer-events": "none" }), pad = s("g", { "aria-label": `Stick ${st.part}` }, s("circle", { cx: p.cx, cy: p.cy, r: R + 1.8, fill: "#0d1112b3", stroke: "#8fc7f5", "stroke-width": .4 }));
      const top = plan.vref, give = (a, b) => { me.send(`input:${st.x}`, +((a + 1) / 2 * top).toFixed(4)); me.send(`input:${st.y}`, +((1 - b) / 2 * top).toFixed(4)); };
      const place = (a, b) => { cap.setAttribute("cx", p.cx + a * R); cap.setAttribute("cy", p.cy + b * R); };
      me.drag(pad, (x, y, w, hh) => { let a = (x - w / 2) / (w / 2) * 1.3, b = (y - hh / 2) / (hh / 2) * 1.3; const d = Math.hypot(a, b); if (d > 1) { a /= d; b /= d; } place(a, b); give(a, b); }, () => { place(0, 0); give(0, 0); }, { arrows: true });
      svg.append(pad, cap);
      painters.push(() => { if (pad.dataset.dragged) return; const a = me.last(`input:${st.x}`), b = me.last(`input:${st.y}`); if (a != null && b != null) place(clamp(a / top * 2 - 1, -1, 1), clamp(1 - b / top * 2, -1, 1)); });
      const push = plan.buttons.find((b) => b.ref === st.part);
      if (push) key(push.id, "push", Math.min(p.cx + p.w / 2 + 3.5, pic.width - 3), p.cy - p.h / 4, 2.6);
    }
    body.append(svg);
    const mark = s("rect", { fill: "none", stroke: "#fff", "stroke-width": .7, "stroke-dasharray": "2 1.2", rx: 1.5, "pointer-events": "none", visibility: "hidden" }); svg.append(mark);
    const whose = (to) => { const [head, name] = to.split(/:(.*)/); return head === "button" ? plan.buttons.find((b) => b.id === name)?.ref : head === "led" ? [...plan.leds, ...plan.rail_leds.map((r) => ({ ...r, id: r.ref }))].find((l) => l.id === name)?.ref
      : head === "load" || head === "screen" || head === "turn" ? name : head === "part" ? name.split("/")[0] : head === "input" ? (plan.sticks.find((x) => x.x === name || x.y === name)?.part || plan.analog.find((x) => x.net === name)?.part) : null; };
    return { show() { for (const paint of painters) paint(); },
      mark(all) {
        const p = all.map(whose).map((r) => r && part(r)).filter(Boolean);
        mark.setAttribute("visibility", p.length ? "visible" : "hidden");
        if (!p.length) return;
        const box = [Math.min(...p.map((q) => q.cx - q.w / 2)), Math.min(...p.map((q) => q.cy - q.h / 2)), Math.max(...p.map((q) => q.cx + q.w / 2)), Math.max(...p.map((q) => q.cy + q.h / 2))];
        for (const [k, v] of Object.entries({ x: box[0] - 1.5, y: box[1] - 1.5, width: box[2] - box[0] + 3, height: box[3] - box[1] + 3 })) mark.setAttribute(k, v);
      } };
  },
});
