/* element {"kind":"bar","title":"Bar","group":"Displays","about":"How full: a level, a share, a temperature.",
 "size":[5,2],"least":[2,2],
 "bind":{"value":{"way":"out","takes":["number"],"label":"What it shows"}},
 "props":{"min":{"type":"number","default":null,"label":"From"},"max":{"type":"number","default":null,"label":"To"},"unit":{"type":"text","default":null,"label":"Unit"},"colour":{"type":"colour","default":"#d9480f","label":"Colour"},"stands":{"type":"bool","default":false,"label":"Upright"}},
 "fits":{"pwm":10,"load":5}} */
Bench.element("bar", {
  draw(body, me) {
    const { h, figure, clamp } = Bench, w = me.wire("value"), { min, max, unit } = me.range(), up = me.props.stands;
    const fill = h("div", { style: `position:absolute;left:0;bottom:0;${up ? "width:100%" : "height:100%"};background:${me.props.colour}` });
    const text = h("span", { class: "num", style: "font-weight:600;min-width:58px;text-align:right" });
    body.style.cssText = `align-items:${up ? "stretch" : "center"};gap:8px`;
    body.append(h("div", { style: `flex:1;position:relative;background:var(--well);border-radius:4px;overflow:hidden;${up ? "" : "height:16px"}` }, fill), text);
    return { show() { const v = me.last(w.to), k = clamp(((v ?? min) - min) / (max - min || 1), 0, 1) * 100; fill.style[up ? "height" : "width"] = `${k}%`; text.textContent = figure(v, unit); } };
  },
});
