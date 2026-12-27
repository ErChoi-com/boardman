/* element {"kind":"sensor","title":"Sensor","group":"Inputs","about":"What a sensor on the board measures: set the temperature, the light, the movement, and the firmware reads it.",
 "size":[5,4],"least":[4,2],
 "bind":{"values":{"way":"in","takes":["number"],"many":true,"label":"Readings"}},
 "props":{"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"unit":{"type":"text","default":null,"label":"Unit"}},
 "fits":{"sensor":10}} */
Bench.element("sensor", {
  draw(body, me) {
    const { h, figure } = Bench;
    const rows = me.wires("values").map((w) => {
      const min = me.props.min ?? w.is.min ?? 0, max = me.props.max ?? w.is.max ?? 100, unit = me.props.unit ?? w.is.unit;
      const input = h("input", { class: "fader", type: "range", min, max, step: (max - min) / 500, "aria-label": w.label });
      const out = h("span", { class: "num", style: "font-weight:600" });
      const row = { w, input, out, unit, mine: 0 };
      input.addEventListener("input", () => { row.mine = Date.now(); me.send(w.to, +input.value); out.textContent = figure(+input.value, unit); });
      return row;
    });
    body.append(h("div", { style: "flex:1;min-width:0;overflow:auto;padding:4px;display:flex;flex-direction:column;justify-content:safe center" }, rows.map((r) => h("div", { style: "margin-bottom:2px" }, h("div", { style: "display:flex;justify-content:space-between;font-size:13px" }, h("span", { text: rows.length > 1 ? r.w.label : "" }), r.out), r.input))));
    return { show() { for (const r of rows) { const v = me.last(r.w.to); if (v == null || Date.now() - r.mine < 500) continue; r.input.value = v; r.out.textContent = figure(v, r.unit); } } };
  },
});
