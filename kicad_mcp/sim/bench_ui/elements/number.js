/* element {"kind":"number","title":"Number","group":"Displays","about":"One value, large.",
 "size":[4,2],"least":[2,2],
 "bind":{"value":{"way":"out","takes":["number","level","switch"],"label":"What it shows"}},
 "props":{"unit":{"type":"text","default":null,"label":"Unit"},"digits":{"type":"number","default":null,"label":"Decimals"},"times":{"type":"number","default":1,"label":"Multiplied by"},"plus":{"type":"number","default":0,"label":"Then added"}},
 "fits":{}} */
Bench.element("number", {
  draw(body, me) {
    const { h, figure } = Bench, w = me.wire("value"), unit = me.props.unit ?? w.is.unit;
    const text = h("div", { class: "screen num fill", style: "display:grid;place-items:center;font-size:clamp(16px,2.2vw,26px);font-weight:600;white-space:nowrap;overflow:hidden" });
    body.append(text);
    return { show() { let v = me.last(w.to); if (typeof v === "boolean") v = +v; if (v != null) v = v * me.props.times + me.props.plus; text.textContent = v != null && me.props.digits != null ? v.toFixed(Math.min(Math.max(me.props.digits, 0), 9)) + (unit ? " " + unit : "") : figure(v, unit); } };
  },
});
