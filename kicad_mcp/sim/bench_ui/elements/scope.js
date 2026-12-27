/* element {"kind":"scope","title":"Scope","group":"Displays","about":"Values over time, several in one picture. In the circuit a line is as thick as the voltage moves within a step.",
 "size":[11,6],"least":[5,4],"grows":true,
 "bind":{"values":{"way":"out","takes":["number","level","switch"],"many":true,"label":"Values"}},
 "props":{"seconds":{"type":"number","default":null,"label":"Seconds across"},"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"each":{"type":"bool","default":false,"label":"A lane for each"}},
 "fits":{"curves":10,"rails":10}} */
Bench.element("scope", {
  draw(body, me) {
    const { h, figure, last } = Bench, wires = me.wires("values"), COLOURS = ["#7ee0a6", "#ffb454", "#7cc7ff", "#ff8fa3", "#d3b3ff", "#f0f06b", "#66e0d8", "#e0e4e2"];
    const colour = (i) => wires[i].colour || COLOURS[i % COLOURS.length];
    const canvas = h("canvas", { class: "screen", role: "img", "aria-label": me.cfg.title, style: "position:absolute;inset:0;width:100%;height:100%" });
    const names = h("div", { style: "display:flex;flex-wrap:wrap;gap:2px 14px;font-size:12px;padding-top:4px" });
    const texts = wires.map((w, i) => { const v = h("b", { class: "num" }); names.append(h("span", { title: w.to }, h("i", { style: `display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;background:${colour(i)};box-shadow:0 0 0 1px #0006` }), w.label + " ", v)); return v; });
    const box = h("div", { style: "flex:1;min-height:0;position:relative" }, canvas);
    body.append(h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column" }, box, names));
    const nice = (x) => { const p = 10 ** Math.floor(Math.log10(x)), m = x / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; };
    function show() {
      const W = box.clientWidth, H = box.clientHeight, k = devicePixelRatio || 1;
      if (!W || !H) return;
      if (canvas.width !== Math.round(W * k) || canvas.height !== Math.round(H * k)) { canvas.width = Math.round(W * k); canvas.height = Math.round(H * k); }
      const g = canvas.getContext("2d"); g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, W, H);
      const L = 46, R = 8, T = 8, B = 20, now = me.now(), span = me.props.seconds ?? (me.mode() === "circuit" ? Math.max(.01, nice(Math.max(now, .01))) : 10), from = Math.max(now - span, me.mode() === "circuit" ? 0 : now - span);
      const X = (t) => L + (t - from) / span * (W - L - R);
      const lanes = me.props.each ? wires.length : 1;
      const data = wires.map((w) => {
        const q = me.series(w.to);
        if (!q) return [];
        const a = Math.max(0, me.index(q, from)), b = me.index(q, now), out = [], skip = Math.max(1, Math.floor((b - a) / (2 * W)));
        for (let i = a; i <= b; i += skip) {
          let v = q.v[i], lo = Array.isArray(v) ? v[1] : +v, hi = Array.isArray(v) ? v[2] : +v;
          for (let j = i + 1; j < i + skip && j <= b; j++) { const u = q.v[j]; lo = Math.min(lo, Array.isArray(u) ? u[1] : +u); hi = Math.max(hi, Array.isArray(u) ? u[2] : +u); }
          out.push([q.t[i], +last(v), lo, hi]);
        }
        return out;
      });
      g.font = "11px system-ui,sans-serif"; g.lineWidth = 1;
      for (let n = 0; n < lanes; n++) {
        const mine = lanes > 1 ? [data[n]] : data, top = T + n * (H - T - B) / lanes, high = (H - T - B) / lanes - (lanes > 1 ? 6 : 0);
        let lo = Infinity, hi = -Infinity;
        for (const d of mine) for (const p of d) { lo = Math.min(lo, p[2]); hi = Math.max(hi, p[3]); }
        if (lo > hi) { lo = 0; hi = 1; }
        const flat = Math.max(hi - lo, Math.abs(hi) * .04, 1e-6), pad = (flat - (hi - lo)) / 2 + flat * .08;
        lo = me.props.min ?? lo - pad; hi = me.props.max ?? hi + pad;
        const Y = (v) => top + high - (v - lo) / (hi - lo || 1) * high, step = nice((hi - lo) / Math.max(2, high / 34));
        g.strokeStyle = "#24332d"; g.fillStyle = "#8ba397"; g.textAlign = "right"; g.textBaseline = "middle";
        for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) { const y = Math.round(Y(v)) + .5; g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke(); g.fillText(+v.toPrecision(5) + "", L - 6, y); }
        g.save(); g.beginPath(); g.rect(L, top - 2, W - L - R, high + 4); g.clip();
        data.forEach((d, i) => {
          if (lanes > 1 && i !== n || !d.length) return;
          g.fillStyle = g.strokeStyle = colour(i);
          if (d.some((p) => p[3] - p[2] > (hi - lo) / high)) { g.globalAlpha = .45; g.beginPath(); d.forEach((p, j) => { const x0 = j ? X(d[j - 1][0]) : X(p[0]), y = Y(p[3]); g.rect(x0, y, Math.max(1, X(p[0]) - x0), Math.max(1, Y(p[2]) - y)); }); g.fill(); g.globalAlpha = 1; }
          g.lineWidth = 1.6; g.beginPath();
          const lines = Array.isArray(me.series(wires[i].to).v[0]);
          d.forEach((p, j) => { const x = X(p[0]), y = Y(p[1]); if (!j) g.moveTo(x, y); else if (lines) g.lineTo(x, y); else { g.lineTo(x, Y(d[j - 1][1])); g.lineTo(x, y); } });
          g.lineTo(X(now), Y(d[d.length - 1][1])); g.stroke(); g.lineWidth = 1;
        });
        g.restore();
      }
      const ts = nice(span / Math.max(2, (W - L) / 110)); g.fillStyle = "#8ba397"; g.textBaseline = "alphabetic";
      for (let t = Math.ceil(from / ts) * ts; t <= from + span + 1e-12; t += ts) if (t >= 0) { const x = X(t); g.textAlign = x > W - 40 ? "right" : "center"; g.fillText(span < .5 ? `${+(t * 1000).toPrecision(6)} ms` : `${+t.toPrecision(6)} s`, x, H - 5); }
      wires.forEach((w, i) => { texts[i].textContent = figure(+me.last(w.to), w.is.unit); });
    }
    const watch = new ResizeObserver(show); watch.observe(box);
    return { show, gone: () => watch.disconnect() };
  },
});
