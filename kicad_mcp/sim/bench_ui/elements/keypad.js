/* element {"kind":"keypad","title":"Buttons","group":"Inputs","about":"Several buttons in one element, lying as they do on the board: a D-pad, a keypad.",
 "size":[6,5],"least":[3,2],
 "bind":{"keys":{"way":"in","takes":["switch","level"],"many":true,"label":"Buttons"}},
 "props":{"colour":{"type":"colour","default":"#4b5558","label":"Caps"},"latch":{"type":"bool","default":false,"label":"Stay down until pressed again"},"keys":{"type":"text","default":"","label":"Keys on the keyboard, one for each: w a s d"}},
 "fits":{"buttons":10,"inputs":10}} */
Bench.element("keypad", {
  draw(body, me) {
    const { s } = Bench, wires = me.wires("keys"), wide = Math.ceil(Math.sqrt(wires.length));
    const at = wires.map((w, i) => w.at || [i % wide, Math.floor(i / wide)]);
    const cols = Math.max(...at.map((a) => a[0])) + 1, rows = Math.max(...at.map((a) => a[1])) + 1;
    const letters = me.props.keys.trim().split(/\s+/);
    const H = 46, WIDEST = 92;            // a key gets wider with its element, up to twice its height
    let W = 60;
    const keys = wires.map((w, i) => {
      const [c, r] = at[i], cap = s("rect", { x: 4, y: 2, width: W - 8, height: H - 9, rx: 7, fill: w.colour || me.props.colour });
      const text = s("text", { x: W / 2, y: H / 2 + 1.5, "text-anchor": "middle", fill: "#fff", "font-weight": 600, "pointer-events": "none", text: w.label });
      const well = s("rect", { x: 2, y: 2, height: H - 4, rx: 9, fill: "#1d2224" });
      const node = s("g", { "aria-label": w.label }, well, cap, text);
      const size = () => { node.setAttribute("transform", `translate(${c * W} ${r * H})`); well.setAttribute("width", W - 4); cap.setAttribute("width", W - 8); text.setAttribute("x", W / 2); text.setAttribute("font-size", Math.min(14, (W - 14) / w.label.length / .75)); };
      const press = me.press(node, w.to, { latch: me.props.latch, key: letters[i] || "" });
      return { w, cap, press, size };
    });
    const svg = s("svg", {}, keys.map((k) => k.cap.parentNode));
    body.append(svg);
    const fit = () => {
      W = Bench.clamp(svg.clientWidth / cols / ((svg.clientHeight || 1) / rows) * H, 50, WIDEST);
      svg.setAttribute("viewBox", `0 0 ${cols * W} ${rows * H}`);
      for (const k of keys) k.size();
    };
    const watch = new ResizeObserver(fit); watch.observe(svg); fit();
    return { gone: () => watch.disconnect(), show() { for (const k of keys) { const on = me.last(k.w.to); k.press.show(on); k.cap.setAttribute("fill", on ? "var(--hot)" : k.w.colour || me.props.colour); k.cap.setAttribute("y", on ? 5 : 2); } } };
  },
});
