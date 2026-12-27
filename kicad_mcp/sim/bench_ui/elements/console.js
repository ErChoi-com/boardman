/* element {"kind":"console","title":"Serial console","group":"Displays","about":"What the firmware prints on a serial port, and a line to type into it.",
 "size":[11,6],"least":[4,3],"grows":true,"dock":true,
 "bind":{"text":{"way":"both","takes":["text"],"label":"Serial port"}},
 "props":{"ends":{"type":"choice","choices":["\\r\\n","\\n","\\r","nothing"],"default":"\\r\\n","label":"Sent after a line"},"types":{"type":"bool","default":true,"label":"With a line to type in"}},
 "fits":{"serial":10}} */
Bench.element("console", {
  draw(body, me) {
    const { h } = Bench, w = me.wire("text"), KEEP = 20000;
    const out = h("pre", { class: "screen", tabindex: 0, "aria-label": `${me.cfg.title}: output`, style: "flex:1;min-height:0;overflow:auto;margin:0;padding:8px 10px;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere" });
    const input = h("input", { "aria-label": "Type into the serial port", placeholder: "Type and press Enter", autocapitalize: "off", autocomplete: "off", spellcheck: false, style: "flex:1;min-width:0;border:1px solid var(--face-edge);border-radius:4px;background:var(--field);padding:5px 8px;font-family:ui-monospace,Menlo,Consolas,monospace" });
    const form = h("form", { style: "display:flex;gap:6px;margin-top:6px", onsubmit(e) { e.preventDefault(); me.send(w.to, input.value + { "\\r\\n": "\r\n", "\\n": "\n", "\\r": "\r", nothing: "" }[me.props.ends]); input.value = ""; } }, input, h("button", { text: "Send", style: "border:0;border-radius:4px;background:var(--well);padding:0 12px" }));
    body.append(h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column" }, out, me.props.types ? form : null));
    let done = 0, from = null;
    return { show() {
      const q = me.series(w.to);
      if (!q) { if (done) { out.textContent = ""; done = 0; } return; }
      const n = me.index(q, me.now()) + 1;
      if (q !== from || n < done) { out.textContent = ""; done = 0; from = q; }
      if (n === done) return;
      const low = out.scrollTop + out.clientHeight >= out.scrollHeight - 6;
      out.textContent = (out.textContent + q.v.slice(done, n).join("")).slice(-KEEP); done = n;
      if (low) out.scrollTop = out.scrollHeight;
    } };
  },
});
