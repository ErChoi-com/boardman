/* element {"kind":"generator","title":"Signal generator","group":"Inputs","about":"Puts a wave on an analog input, a pin or a sensor's reading. Live takes slow ones; the circuit run takes a square wave of any speed.",
 "size":[6,5],"least":[5,4],
 "bind":{"value":{"way":"in","takes":["number","level"],"label":"Where it goes"}},
 "props":{"max":{"type":"number","default":null,"label":"Highest it may give"}},
 "fits":{}} */
Bench.element("generator", {
  draw(body, me) {
    const { h, s } = Bench, w = me.wire("value"), top = me.props.max ?? w.is.max ?? 1;
    const g = { wave: "sine", hz: 1, low: 0, high: top, duty: .5 };
    let on = false, by = "";            // by: what this last took from the server's word on it
    const shape = s("path", { fill: "none", stroke: "#7ee0a6", "stroke-width": 2, "vector-effect": "non-scaling-stroke" });
    const view = s("svg", { viewBox: "0 -1.1 200 2.2", preserveAspectRatio: "none", class: "screen", style: "height:46px;width:100%;display:block" }, shape);
    const at = (p) => ({ sine: -Math.cos(2 * Math.PI * p), square: p < g.duty ? 1 : -1, triangle: p < .5 ? 4 * p - 1 : 3 - 4 * p, ramp: 2 * p - 1, steady: 1 })[g.wave];
    const paint = () => shape.setAttribute("d", "M" + Array.from({ length: 201 }, (_, i) => `${i} ${-at(i / 100 % 1)}`).join("L"));
    const give = () => { paint(); if (on) me.send(w.to, { ...g }); };
    const fields = {};
    const field = (name, k, min, max, step) => h("label", { style: "font-size:12px;color:var(--ink-dim);flex:1;min-width:0", text: name }, fields[k] = h("input", { type: "number", min, max, step, value: g[k], style: "width:100%;border:1px solid var(--face-edge);border-radius:4px;padding:3px 5px;background:var(--field);color:var(--ink)", onchange(e) { if (e.target.value !== "" && e.target.checkValidity()) { g[k] = +e.target.value; give(); } } }));
    const kind = h("select", { "aria-label": "Wave", style: "flex:1;border:1px solid var(--face-edge);border-radius:4px;background:var(--field);min-height:30px", onchange(e) { g.wave = e.target.value; give(); } }, ["sine", "square", "triangle", "ramp", "steady"].map((x) => h("option", { value: x, text: x })));
    const light = () => { power.textContent = on ? "On" : "Off"; power.setAttribute("aria-pressed", on); power.style.background = on ? "var(--hot)" : "var(--well)"; power.style.color = on ? "#fff" : ""; };
    const power = h("button", { text: "Off", "aria-pressed": false, style: "border:0;border-radius:4px;min-width:52px;background:var(--well)", onclick() {
      on = !on; light();
      me.send(w.to, on ? { ...g } : w.is.type === "level" ? null : g.low);
    } });
    body.append(h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column;gap:6px" }, h("div", { style: "display:flex;gap:6px" }, kind, power), view, h("div", { style: "display:flex;gap:6px" }, field("Hz", "hz", .01, 1e5, "any"), field("From", "low", null, top, "any"), field("To", "high", null, top, "any"))));
    paint();
    return { show() {                   // a wave that runs already, given by another window, by Claude, or before the page was loaded
      const now = me.given(w.to), said = JSON.stringify(now ?? null), runs = now != null && typeof now === "object";
      if (said === by) return;
      by = said; on = runs;
      if (runs) { Object.assign(g, now); kind.value = g.wave; for (const [k, f] of Object.entries(fields)) if (f !== document.activeElement) f.value = g[k]; paint(); }
      light();
    } };
  },
});
