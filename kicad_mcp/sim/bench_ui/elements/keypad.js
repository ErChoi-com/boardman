/* element {"kind":"keypad","title":"Buttons","group":"Inputs","about":"Several buttons in one element, lying as they do on the board: a D-pad, a keypad.",
 "size":[6,5],"least":[3,2],
 "bind":{"keys":{"way":"in","takes":["switch","level"],"many":true,"label":"Buttons"}},
 "props":{"colour":{"type":"colour","default":"#4b5558","label":"Caps"},"latch":{"type":"bool","default":false,"label":"Stay down until pressed again"},"keys":{"type":"text","default":"","label":"Keys on the keyboard, one for each: w a s d"}},
 "fits":{"buttons":10}} */
Bench.element("keypad", {
  draw(body, me) {
    const { s } = Bench, wires = me.wires("keys"), wide = Math.ceil(Math.sqrt(wires.length));
    const at = wires.map((w, i) => w.at || [i % wide, Math.floor(i / wide)]);
    const cols = Math.max(...at.map((a) => a[0])) + 1, rows = Math.max(...at.map((a) => a[1])) + 1;
    const letters = me.props.keys.trim().split(/\s+/);
    const W = 60, H = 46;
    const keys = wires.map((w, i) => {
      const [c, r] = at[i], cap = s("rect", { x: 4, y: 2, width: W - 8, height: H - 9, rx: 7, fill: w.colour || me.props.colour });
      const text = s("text", { x: W / 2, y: H / 2 + 1.5, "text-anchor": "middle", fill: "#fff", "font-size": w.label.length > 6 ? 9.5 : w.label.length > 3 ? 11.5 : 14, "font-weight": 600, "pointer-events": "none", text: w.label });
      const node = s("g", { transform: `translate(${c * W} ${r * H})`, "aria-label": w.label }, s("rect", { x: 2, y: 2, width: W - 4, height: H - 4, rx: 9, fill: "#1d2224" }), cap, text);
      const press = me.press(node, w.to, { latch: me.props.latch, key: letters[i] || "" });
      return { w, cap, text, press };
    });
    body.append(s("svg", { viewBox: `0 0 ${cols * W} ${rows * H}` }, keys.map((k) => k.cap.parentNode)));
    return { show() { for (const k of keys) { const on = me.last(k.w.to); k.press.show(on); k.cap.setAttribute("fill", on ? "var(--hot)" : k.w.colour || me.props.colour); k.cap.setAttribute("y", on ? 5 : 2); } } };
  },
});
