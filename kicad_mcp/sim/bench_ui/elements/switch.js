/* element {"kind":"switch","title":"Switch","group":"Inputs","about":"On, off, or let go: a level held on a pin, a button kept down, a yes-or-no value.",
 "size":[4,3],"least":[3,2],
 "bind":{"level":{"way":"in","takes":["level","switch","number"],"label":"What it switches"}},
 "props":{"on":{"type":"text","default":"High","label":"Name of on"},"off":{"type":"text","default":"Low","label":"Name of off"}},
 "fits":{"level":10}} */
Bench.element("switch", {
  draw(body, me) {
    const { h } = Bench, w = me.wire("level"), free = w.is.type === "level";
    const choices = [[me.props.off, false], ...(free ? [["Free", null]] : []), [me.props.on, true]];
    const buttons = choices.map(([text, v]) => h("button", { text, style: "flex:1;border:0;background:none;border-radius:4px;min-height:30px;padding:0 4px", onclick() { me.send(w.to, w.is.type === "number" ? +v : v); show(); } }));
    const lamp = h("span", { class: "num tag", style: "align-self:center;margin-left:8px" });
    const row = h("div", { role: "group", "aria-label": me.cfg.title, style: "display:flex;flex:1;background:var(--well);border-radius:6px;padding:3px;box-shadow:0 1px 3px #0003 inset" }, buttons);
    body.style.alignItems = "center"; body.append(row); if (free) body.append(lamp);
    function show() {
      const now = me.last(w.to), held = me.given(w.to) ?? null;      // the server knows what holds it: another window may have, or this one before
      buttons.forEach((b, i) => {
        const on = free ? choices[i][1] === held : !!now === choices[i][1];
        b.setAttribute("aria-pressed", on); b.style.background = on ? choices[i][1] ? "var(--hot)" : "var(--ink)" : "none"; b.style.color = on ? "#fff" : "var(--ink)";
      });
      lamp.textContent = now == null ? "" : now >= .5 ? "reads 1" : "reads 0";
    }
    return { show };
  },
});
