/* element {"kind":"readout","title":"Readout","group":"Displays","about":"Several values by name, each with its last few seconds as a small curve.",
 "size":[5,5],"least":[4,2],"grows":true,
 "bind":{"values":{"way":"out","takes":["number","level","switch"],"many":true,"label":"Values"}},
 "props":{"seconds":{"type":"number","default":5,"label":"Seconds in the curves"}},
 "fits":{"numbers":10}} */
Bench.element("readout", {
  draw(body, me) {
    const { h, s, figure } = Bench;
    const rows = me.wires("values").map((w) => {
      const path = s("path", { fill: "none", stroke: w.colour || "#7ee0a6", "stroke-width": 1.5, "vector-effect": "non-scaling-stroke" }), text = h("span", { class: "num", style: "font-weight:600;text-align:right" });
      const el = h("div", { title: w.to, style: "display:grid;grid-template-columns:minmax(48px,1fr) minmax(0,2fr) 64px;gap:12px;align-items:center;padding:2px 10px;flex:1 0 27px;max-height:44px;border-bottom:1px solid var(--screen-line)" },
        h("span", { text: w.label, style: "color:var(--screen-dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }), s("svg", { viewBox: "0 0 100 20", preserveAspectRatio: "none", style: "width:100%;height:18px", "aria-hidden": true }, path), text);
      return { w, path, text, el };
    });
    body.append(h("div", { class: "screen fill", style: "overflow:auto;font-size:13px;display:flex;flex-direction:column" }, rows.map((r) => r.el)));
    return { show() {
      const now = me.now(), from = now - me.props.seconds;
      for (const r of rows) {
        r.text.textContent = figure(+me.last(r.w.to), r.w.is.unit);
        const q = me.series(r.w.to);
        if (!q) continue;
        const a = Math.max(0, me.index(q, from)), b = me.index(q, now), v = [];
        for (let i = a; i <= b; i += Math.max(1, Math.floor((b - a) / 120))) v.push([q.t[i], +Bench.last(q.v[i])]);
        if (!v.length) { r.path.setAttribute("d", ""); continue; }
        const lo = Math.min(...v.map((p) => p[1])), hi = Math.max(...v.map((p) => p[1])), high = Math.max(hi - lo, 2 * Bench.least(r.w.is, lo, hi)), y = (x) => 10 - 16 * (x - (lo + hi) / 2) / high;
        let d = "";
        for (const [t, x] of v) { const X = Math.max(0, (t - from) / me.props.seconds * 100); d += d ? `H${X}V${y(x)}` : `M${X} ${y(x)}`; }
        r.path.setAttribute("d", d + "H100");
      }
    } };
  },
});
