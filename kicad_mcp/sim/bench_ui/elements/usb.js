/* element {"kind":"usb","title":"USB host","group":"Tools","about":"What a computer on the other end sees: whether it took the board, the last report field by field; and a report sent to the board.",
 "size":[6,6],"least":[5,4],"whole":"usb","bind":{},"props":{},
 "fits":{"usb":10}} */
Bench.element("usb", {
  draw(body, me) {
    const { h } = Bench;
    const state = h("div", { style: "font-size:13px;font-weight:600" }), list = h("div", { class: "screen num", style: "flex:1;min-height:0;overflow:auto;font-size:12px;padding:6px 10px" });
    const input = h("input", { "aria-label": "Report to the board, as hex", placeholder: "Report to the board, hex: 80", style: "flex:1;min-width:0;border:1px solid var(--face-edge);border-radius:4px;background:#fff;padding:5px 8px" });
    body.append(h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column;gap:6px" }, state, list, h("form", { style: "display:flex;gap:6px", onsubmit(e) { e.preventDefault(); if (input.value.trim()) me.send("usb:out", input.value.trim()); } }, input, h("button", { text: "Send", style: "border:0;border-radius:4px;background:var(--well);padding:0 12px" }))));
    return { show() {
      const u = me.last("usb:state");
      if (!u) { state.textContent = "Nothing seen yet"; return; }
      state.textContent = u.configured ? `Taken by the computer: ${u.interfaces.join(", ") || "no interface"}` : "Not taken by the computer yet";
      list.replaceChildren(...(u.fields ? Object.entries(u.fields).map(([k, v]) => h("div", { style: "display:flex;justify-content:space-between;gap:12px;padding:2px 0" }, h("span", { text: k, style: "color:var(--screen-dim)" }), h("b", { text: Array.isArray(v) ? v.join(" ") || "none" : String(v) }))) : u.errors.map((t) => h("div", { text: t }))));
    } };
  },
});
