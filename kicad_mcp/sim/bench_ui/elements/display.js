/* element {"kind":"display","title":"Display","group":"Displays","about":"What a display on the board shows: an SSD1306 OLED's pixels, a character display's text.",
 "size":[8,6],"least":[6,3],"grows":true,
 "bind":{"screen":{"way":"out","takes":["screen"],"label":"Display"}},
 "props":{"colour":{"type":"colour","default":"#9fe8ff","label":"Colour of what is lit"},"back":{"type":"colour","default":null,"label":"Colour behind"}},
 "fits":{"screen":10}} */
Bench.element("display", {
  draw(body, me) {
    const { h } = Bench, w = me.wire("screen"), text = w.is.looks === "characters", CELL = [6, 9];
    const canvas = h("canvas", { role: "img", "aria-label": me.cfg.title, style: `max-width:100%;max-height:100%;image-rendering:pixelated;border-radius:4px;border:${text ? "8px solid #20282a" : "6px solid #0a0d0e"};background:#0a0d0e` });
    body.style.cssText = "align-items:center;justify-content:center"; body.append(canvas);
    const ink = me.props.colour, back = me.props.back ?? (text ? "#1c4fd8" : "#05080a"), g = canvas.getContext("2d");
    const bytes = (x) => Uint8Array.from(x.match(/../g) || [], (b) => parseInt(b, 16));
    let was = null;
    const size = (cw, ch) => {
      if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
      const k = Math.min((body.clientWidth - 36) / cw, (body.clientHeight - 28) / ch);
      canvas.style.width = `${Math.max(1, k) * cw + 14}px`; canvas.style.height = "auto";
    };
    function pixels(f) {
      size(w.is.columns, f.rows);
      g.fillStyle = back; g.fillRect(0, 0, canvas.width, canvas.height);
      if (!f.on) return;
      g.fillStyle = ink; g.globalAlpha = .35 + .65 * f.light;
      bytes(f.bits).forEach((b, i) => { if (b) for (let k = 0; k < 8; k++) if (b >> (7 - k) & 1) g.fillRect((i * 8 + k) % canvas.width, Math.floor(i * 8 / canvas.width), 1, 1); });
      g.globalAlpha = 1;
    }
    function characters(f) {
      const K = 4, cw = CELL[0] * K, ch = CELL[1] * K, codes = bytes(f.text), font = bytes(f.font), cols = w.is.columns, rows = w.is.rows;
      size(cols * cw, rows * ch);
      g.fillStyle = back; g.fillRect(0, 0, canvas.width, canvas.height);
      const starts = f.lines === 2 ? [0, 40, cols, 40 + cols] : [0];
      g.textAlign = "center"; g.textBaseline = "middle"; g.font = `600 ${ch * .82}px ui-monospace,Menlo,Consolas,monospace`;
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
        const x = c * cw, y = r * ch;
        g.fillStyle = "#ffffff14"; g.fillRect(x + 1, y + 1, cw - 2, ch - 2);
        if (!f.on || starts[r] == null) continue;
        const line = starts[r] >= 40 ? 40 : 0, at = line + (starts[r] - line + c + f.shift) % 40, code = codes[at];
        g.fillStyle = ink;
        if (code < 16) { for (let j = 0; j < 8; j++) for (let i = 0; i < 5; i++) if (font[(code & 7) * 8 + j] >> (4 - i) & 1) g.fillRect(x + (i + .5) * K, y + (j + .5) * K, K - .6, K - .6); }
        else g.fillText({ 0x7e: "→", 0x7f: "←", 0xdf: "°", 0xe4: "µ", 0xf4: "Ω", 0xff: "█" }[code] || (code < 0x7e ? String.fromCharCode(code) : "·"), x + cw / 2, y + ch * .54);
        if (f.cursor === at) g.fillRect(x + 2, y + ch - 5, cw - 4, 3);
      }
    }
    const show = () => { const f = me.last(w.to); if (!f || f === was) return; was = f; text ? characters(f) : pixels(f); };
    const watch = new ResizeObserver(() => { was = null; show(); }); watch.observe(body);
    return { show, gone: () => watch.disconnect() };
  },
});
