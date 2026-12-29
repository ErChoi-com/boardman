/* element {"kind":"history","title":"What happened","group":"Tools","about":"A line for each thing on the page that changed, on one time line. Point at a moment and the whole page shows it.",
 "size":[24,5],"least":[8,3],"grows":true,"dock":true,
 "bind":{"values":{"way":"out","takes":["number","level","switch"],"many":true,"optional":true,"label":"Only these"}},
 "props":{"seconds":{"type":"number","default":null,"label":"Seconds across"}},
 "fits":{"happened":10}} */
Bench.element("history", {
  draw(body, me) {
    const { h, figure, clamp, last } = Bench, ROW = 24, AXIS = 20, STEPS = [.005, .01, .02, .05, .1, .2, .5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600];
    const names = h("div", { class: "lane-names" }), values = h("div", { class: "lane-values num" }), canvas = h("canvas", { "aria-hidden": true });
    const lanes = h("div", { class: "lanes" }, names, h("div", { class: "lane-lines" }, canvas), values), axis = h("canvas", { class: "axis", "aria-hidden": true });
    const none = h("p", { class: "lanes-none", text: "Press, turn or tilt something: each thing that changes gets a line here." });
    const scale = h("div", { class: "lane-scale" }, h("button", { text: "−", title: "More time across", "aria-label": "More time across", onclick: () => zoom(1) }), h("span", { class: "num" }), h("button", { text: "+", title: "Less time across", "aria-label": "Less time across", onclick: () => zoom(-1) }));
    body.append(h("div", { class: "screen fill history" }, none, h("div", { class: "lanes-scroll" }, lanes), h("div", { class: "lane-axis" }, scale, axis, h("span"))));
    let span = null, rows = [], range = [0, 1];
    const auto = () => me.props.seconds ?? (me.mode() === "circuit" ? STEPS.find((s) => s >= me.end()) || 600 : 10);
    function zoom(d) { const at = STEPS.findIndex((s) => s >= (span ?? auto()) - 1e-9); span = STEPS[clamp((at < 0 ? STEPS.length - 1 : at) + d, 0, STEPS.length - 1)]; Bench.touch(); }
    canvas.parentNode.addEventListener("wheel", (e) => { if (e.ctrlKey) { e.preventDefault(); zoom(Math.sign(e.deltaY)); } }, { passive: false });
    const look = (x, _, w) => me.look(clamp(range[0] + x / w * (range[1] - range[0]), 0, me.end()));
    me.drag(canvas.parentNode, look); me.drag(axis, look);

    function wires() {                  // what was chosen, else everything the page's elements are joined to: what goes in first
      const mine = me.wires("values");
      if (mine.length) return mine.map((w) => ({ ...w, given: false }));
      const all = new Map(), desk = Bench.desk;
      for (const e of desk.elements) for (const [slot, b] of Object.entries(desk.kinds[e.kind]?.bind || {})) {
        if (e.kind === "history") continue;
        const v = e.bind?.[slot], list = v == null ? [] : Array.isArray(v) ? v : [v];
        for (const w of list) {
          const to = w.to || w, is = desk.joined[to];
          if (!is || is.wrong || !["number", "level", "switch", "turn"].includes(is.type)) continue;
          if (!all.has(to)) all.set(to, { to, is, given: b.way === "in", label: w.label || (b.many || list.length > 1 ? is.title : Object.keys(e.bind).length > 1 && !["drive", "light", "value"].includes(slot) ? `${e.title} ${slot}` : e.title) });
        }
      }
      return [...all.values()].sort((a, b) => b.given - a.given);
    }
    function sized(c, w, hh) {
      const k = devicePixelRatio || 1;
      if (c.width !== Math.round(w * k) || c.height !== Math.round(hh * k)) { c.width = Math.round(w * k); c.height = Math.round(hh * k); c.style.height = `${hh}px`; }
      const g = c.getContext("2d"); g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, w, hh);
      return g;
    }
    function show() {
      const css = getComputedStyle(body), hot = css.getPropertyValue("--hot"), line = css.getPropertyValue("--screen-line"), dim = css.getPropertyValue("--screen-dim");
      const plain = (w) => w.is.type === "number" || w.is.type === "turn", now = wires().filter((w) => { const q = me.series(w.to); return me.wires("values").length || q && q.t.length > 1 && (!plain(w) || q.hi - q.lo > Bench.least(w.is, q.lo, q.hi)); });
      if (now.map((w) => w.to + w.label).join() !== rows.map((w) => w.to + w.label).join()) {
        rows = now;
        names.replaceChildren(...rows.map((w) => h("div", { text: w.label, title: `${w.label} (${w.to})` })));
        values.replaceChildren(...rows.map(() => h("div")));
      }
      none.hidden = !!rows.length; lanes.parentNode.hidden = !rows.length;
      const W = canvas.parentNode.clientWidth, across = span ?? auto(), from = Math.max(me.end() - across, 0);
      range = [from, from + across]; scale.children[1].textContent = across < 1 ? `${across * 1000} ms` : `${across} s`;
      if (!W) return;
      const X = (t) => (t - from) / across * W, g = sized(canvas, W, Math.max(1, rows.length * ROW)), t = me.now();
      rows.forEach((w, n) => {
        const top = n * ROW + 5, high = ROW - 10, q = me.series(w.to), on = !plain(w);
        g.fillStyle = line; g.fillRect(0, (n + 1) * ROW - 1, W, 1);
        if (!q) return;
        const a = Math.max(0, me.index(q, from)), b = me.index(q, range[1]), p = [], skip = Math.max(1, Math.floor((b - a) / (2 * W)));
        for (let i = a; i <= b; i += skip) { let v = q.v[i], lo = Array.isArray(v) ? v[1] : +v, hi = Array.isArray(v) ? v[2] : +v; for (let j = i + 1; j < i + skip && j <= b; j++) { const u = q.v[j]; lo = Math.min(lo, Array.isArray(u) ? u[1] : +u); hi = Math.max(hi, Array.isArray(u) ? u[2] : +u); } p.push([X(q.t[i]), +last(v), lo, hi]); }
        if (!p.length) return;
        let lo = Math.min(...p.map((x) => x[2])), hi = Math.max(...p.map((x) => x[3]));
        if (on) { lo = 0; hi = 1; } else { const more = Bench.least(w.is, lo, hi) * 2 - (hi - lo); if (more > 0) { lo -= more / 2; hi += more / 2; } }
        const Y = (v) => top + high - (v - lo) / (hi - lo) * high;
        g.strokeStyle = g.fillStyle = w.colour || (w.given ? "#ffb454" : "#7ee0a6"); g.lineWidth = 1.5;
        g.globalAlpha = .28;
        p.forEach((x, i) => { const right = i + 1 < p.length ? p[i + 1][0] : X(Math.min(me.end(), range[1])); if (on ? x[3] > 0 : x[3] > x[2]) g.fillRect(x[0], Y(x[3]), Math.max(1, right - x[0]), Math.max(1, Y(on ? 0 : x[2]) - Y(x[3]))); });
        g.globalAlpha = 1; g.beginPath();
        p.forEach((x, i) => { if (!i) g.moveTo(Math.max(0, x[0]), Y(x[1])); else { g.lineTo(x[0], Y(p[i - 1][1])); g.lineTo(x[0], Y(x[1])); } });
        g.lineTo(X(Math.min(me.end(), range[1])), Y(p[p.length - 1][1])); g.stroke();
      });
      if (!me.follow()) { g.fillStyle = hot; g.fillRect(Math.round(X(t)) - 1, 0, 2, rows.length * ROW); }
      const AW = axis.clientWidth, x = sized(axis, AW, AXIS), step = STEPS.find((s) => s >= across / Math.max(2, AW / 90)) || 600;
      x.fillStyle = dim; x.font = "11px system-ui,sans-serif"; x.textBaseline = "middle";
      const free = me.follow() ? null : clamp(X(t) * AW / W, 24, AW - 24);
      for (let s = Math.ceil(from / step) * step; s <= range[1] + 1e-9; s += step) if (s >= 0 && !(free != null && Math.abs(X(s) * AW / W - free) < 46)) { const at = X(s) * AW / W; x.textAlign = at > AW - 24 ? "right" : at < 24 ? "left" : "center"; x.fillText(across < 1 ? `${+(s * 1000).toPrecision(6)} ms` : `${+s.toPrecision(6)} s`, at, AXIS / 2); }
      if (!me.follow()) { const text = `${t.toFixed(across < 5 ? 3 : 2)} s`, wide = x.measureText(text).width + 10, at = clamp(X(t) * AW / W, wide / 2, AW - wide / 2); x.fillStyle = hot; x.beginPath(); x.roundRect(at - wide / 2, 1, wide, AXIS - 3, 3); x.fill(); x.fillStyle = "#fff"; x.textAlign = "center"; x.fillText(text, at, AXIS / 2); }
      rows.forEach((w, n) => { const v = me.last(w.to), text = v == null ? "" : w.is.type === "switch" ? (v ? "pressed" : "up") : /^(led|load|duty):/.test(w.to) && w.is.max === 1 ? (/^led/.test(w.to) && (v >= .995 || !v) ? (v ? "on" : "off") : `${Math.round(v * 100)}%`) : w.is.type === "level" ? (v ? "1" : "0") : figure(+v, w.is.unit); if (values.children[n].textContent !== text) values.children[n].textContent = text; });
    }
    const watch = new ResizeObserver(() => Bench.touch()); watch.observe(body);
    return { show, gone: () => watch.disconnect() };
  },
});
