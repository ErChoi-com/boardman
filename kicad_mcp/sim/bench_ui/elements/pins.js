/* element {"kind":"pins","title":"All pins","group":"Tools","about":"Every wired pin of the microcontroller: how the firmware set it up, its level, what drives it.",
 "size":[11,7],"least":[6,4],"grows":true,"dock":true,"whole":"pins","bind":{},"props":{},
 "fits":{"pins":10}} */
Bench.element("pins", {
  draw(body, me) {
    const { h } = Bench, by = (p) => p.replace(/\d+/, (d) => d.padStart(3, "0"));
    const names = Object.keys(me.plan.pins).sort((a, b) => by(a) < by(b) ? -1 : 1);
    const cell = "padding:4px 8px;border-bottom:1px solid var(--face-edge);text-align:left;white-space:nowrap";
    const rows = names.map((p) => { const cells = [p, me.plan.pins[p].net, "", "", ""].map((t) => h("td", { text: t, style: cell })); return { p, cells }; });
    body.append(h("div", { style: "flex:1;overflow:auto", tabindex: 0 }, h("table", { class: "num", style: "border-collapse:collapse;width:100%;font-size:12px" }, h("thead", {}, h("tr", {}, ["Pin", "Net", "Level", "Set up as", "Pull"].map((t) => h("th", { text: t, style: cell + ";position:sticky;top:0;background:var(--face)" })))), h("tbody", {}, rows.map((r) => h("tr", {}, r.cells))))));
    const MODES = { in: "input", out: "output", af: "peripheral", analog: "analog" };
    return { show() { for (const r of rows) {
      const q = me.last(`setup:${r.p}`), v = me.last(`pin:${r.p}`);
      if (!q) continue;
      const now = [q.volts != null && me.mode() === "live" ? `${q.volts} V given` : v == null ? "" : v > 0 && v < 1 ? `${(v * 100).toFixed(1)}% high` : v ? "1" : "0", MODES[q.mode] + (q.timer ? ` (${q.timer})` : ""), q.pull || ""];
      now.forEach((t, i) => { if (r.cells[i + 2].textContent !== t) r.cells[i + 2].textContent = t; });
    } } };
  },
});
