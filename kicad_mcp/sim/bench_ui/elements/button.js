/* element {"kind":"button","title":"Push button","group":"Inputs","about":"Pressed while you hold it. Shift-click, or two fingers' patience: hold several at once.",
 "size":[3,3],"least":[2,2],
 "bind":{"press":{"way":"in","takes":["switch","level"],"label":"What it presses"}},
 "props":{"colour":{"type":"colour","default":"#4b5558","label":"Cap"},"latch":{"type":"bool","default":false,"label":"Stays down until pressed again"},"key":{"type":"text","default":"","label":"Key on the keyboard"}},
 "fits":{"button":10}} */
Bench.element("button", {
  draw(body, me) {
    const { s } = Bench, to = me.wire("press").to;
    const cap = s("circle", { cx: 50, cy: 48, r: 32, fill: me.props.colour });
    const node = s("g", { "aria-label": me.cfg.title }, s("circle", { cx: 50, cy: 50, r: 45, fill: "var(--ring)" }), s("circle", { cx: 50, cy: 50, r: 39, fill: "#1d2224" }), cap,
      s("ellipse", { cx: 50, cy: 34, rx: 20, ry: 9, fill: "#fff", opacity: .16, "pointer-events": "none" }));
    body.append(s("svg", { viewBox: "0 0 100 100" }, node));
    const press = me.press(node, to, { latch: me.props.latch, key: me.props.key });
    return { show() { const on = me.last(to); press.show(on); cap.setAttribute("cy", on ? 51 : 48); cap.setAttribute("fill", on ? "var(--hot)" : me.props.colour); } };
  },
});
