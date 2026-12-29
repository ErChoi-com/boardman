/* element {"kind":"lamps","title":"Lamps","group":"Displays","about":"A row of levels, one small lamp each: output pins, flags.",
 "size":[5,4],"least":[3,2],
 "bind":{"levels":{"way":"out","takes":["level","switch","number"],"many":true,"label":"Levels"}},
 "props":{"colour":{"type":"colour","default":"#ffb000","label":"Colour"}},
 "fits":{"levels":10}} */
Bench.element("lamps", {
  draw(body, me) {
    const { h } = Bench, wires = me.wires("levels");
    const dots = wires.map(() => h("span", { style: "width:13px;height:13px;border-radius:50%;flex:none;box-shadow:0 0 0 2px #2a3032" }));
    body.append(h("div", { style: "flex:1;display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:6px 10px;align-content:start;overflow:auto;padding:3px" }, wires.map((w, i) => h("div", { title: w.to, style: "display:flex;gap:8px;align-items:center;font-size:13px;min-width:0" }, dots[i], h("span", { text: w.label, style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" })))));
    return { show() { wires.forEach((w, i) => { const v = +me.last(w.to) || 0; dots[i].style.background = v ? `color-mix(in srgb, ${w.colour || me.props.colour} ${35 + 65 * Math.min(v, 1)}%, #2a3032)` : "#14191a"; }); } };
  },
});
