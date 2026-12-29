/* element {"kind":"usb","title":"USB host","group":"Tools","about":"What a computer on the other end sees: whether it took the board, the last report field by field; and a report sent to the board.",
 "size":[6,6],"least":[5,4],"grows":true,"whole":"usb","bind":{},"props":{},
 "fits":{"usb":10}} */
Bench.element("usb", {
  draw(body, me) {
    const { h } = Bench;
    const state = h("div", { style: "font-size:13px;font-weight:600" }), list = h("div", { class: "screen num", style: "flex:1;min-height:0;overflow:auto;font-size:12px;padding:6px 10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:0 24px;align-content:start" });
    const input = h("input", { "aria-label": "Report to the board, as hex", placeholder: "Report to the board, hex: 80", style: "flex:1;min-width:0;border:1px solid var(--face-edge);border-radius:4px;background:var(--field);padding:5px 8px" });
    body.append(h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column;gap:6px" }, state, list, h("form", { style: "display:flex;gap:6px", onsubmit(e) { e.preventDefault(); if (input.value.trim()) me.send("usb:out", input.value.trim()); } }, input, h("button", { text: "Send", style: "border:0;border-radius:4px;background:var(--well);padding:0 12px" }))));
    const row = (k, v, all) => h("div", { style: (all ? "grid-column:1/-1;" : "") + "display:flex;justify-content:space-between;align-items:center;gap:12px;padding:2px 0" }, h("span", { text: k, style: "color:var(--screen-dim)" }), v);
    const lamp = (f, on) => h("span", { text: f.match(/\d+$/)[0], title: `${f}: ${on}`, style: `min-width:20px;text-align:center;border-radius:3px;font-size:11px;padding:1px 2px;${on ? "background:var(--hot);color:#fff" : "background:var(--screen-line);color:var(--screen-dim)"}` });
    return { show() {
      const u = me.last("usb:state");
      if (!u) { state.textContent = "Nothing seen yet"; return; }
      state.textContent = u.configured ? `Connected as ${u.interfaces.join(", ") || "a device without an interface"}` : "Not connected yet";
      const all = Object.entries(u.fields || {}), rows = [];
      for (let i = 0; i < all.length; i++) {        // Button 1, Button 2 ... are one row of lamps
        const [k, v] = all[i], name = k.replace(/\s*\d+$/, "");
        let n = i;
        while (n < all.length && name !== k && all[n][0].replace(/\s*\d+$/, "") === name && (all[n][1] === 0 || all[n][1] === 1)) n++;
        if (n - i > 2) { rows.push(row(name + "s", h("span", { style: "display:flex;flex-wrap:wrap;gap:3px;justify-content:flex-end" }, all.slice(i, n).map(([f, on]) => lamp(f, on))), true)); i = n - 1; }
        else rows.push(row(k, h("b", { text: Array.isArray(v) ? v.join(" ") || "none" : String(v) })));
      }
      const said = JSON.stringify(u.fields || u.errors);
      if (list.dataset.said !== said) { list.dataset.said = said; list.replaceChildren(...(u.fields ? rows : u.errors.map((t) => h("div", { text: t })))); }
    } };
  },
});
