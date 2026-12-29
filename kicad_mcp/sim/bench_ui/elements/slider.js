/* element {"kind":"slider","title":"Slider","group":"Inputs","about":"Sets a voltage, a sensor's reading or a variable.",
 "size":[5,2],"least":[3,2],
 "bind":{"value":{"way":"in","takes":["number"],"label":"What it sets"}},
 "props":{"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"unit":{"type":"text","default":null,"label":"Unit"},"step":{"type":"number","default":null,"label":"Step"}},
 "fits":{"analog":10,"pot":4,"thermistor":1,"light":1}} */
Bench.element("slider", {
  draw(body, me) {
    const { h, figure } = Bench, w = me.wire("value"), { min, max, unit } = me.range();
    const input = h("input", { class: "fader", type: "range", min, max, step: me.props.step ?? (max - min) / 1000, "aria-label": me.cfg.title });
    const out = h("span", { class: "num", style: "min-width:68px;text-align:right;font-weight:600" });
    let mine = 0;
    input.addEventListener("input", () => { mine = Date.now(); me.send(w.to, +input.value); out.textContent = figure(+input.value, unit); });
    body.style.cssText = "align-items:center;gap:8px"; body.append(input, out);
    return { show() { const v = me.last(w.to); if (v == null || Date.now() - mine < 500) return; input.value = v; out.textContent = figure(v, unit); } };
  },
});
