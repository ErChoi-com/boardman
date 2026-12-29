/* The chip: its blocks on the side of the circuit, the processor on the side of the firmware, and what goes between them. */
import { h, often, plain } from "/inside.js";

export default class {
  constructor({ body, side }, ground) {
    this.ground = ground; this.body = body; this.tiles = new Map();
    side.textContent = [ground.name, ground.cpu].filter(Boolean).join(" · ");
    this.wires = h("svg:svg", { class: "links", "aria-hidden": "true" });
    this.list = h("div", { class: "blocks" });
    this.cpu = h("div", { class: "cpu" }, h("b", { text: "Processor" }), this.doing = h("span"), this.irq = h("span", { class: "irq" }));
    this.rest = h("p", { class: "rest" });
    body.append(this.wires, h("div", { class: "col" }, this.list, this.rest), this.cpu);
    new ResizeObserver(() => { this.reveal(); this.link(); }).observe(body);     // also when its tab is opened
  }
  has(step) { return step.lit.some((p) => /^(block|pin|interrupt|out):/.test(p)); }
  tile(b) {
    if (this.tiles.has(b.name)) return this.tiles.get(b.name);
    const t = { b, pins: new Map() };
    t.el = h("div", { class: "block" }, h("div", { class: "head" }, h("b", { text: b.name }), t.rate = h("small")),
      h("div", { class: "pins" }, b.pins.map((p) => { const e = h("span", { text: this.ground.pins[p] || p, title: p }); t.pins.set(p, e); return e; })), t.say = h("div", { class: "say" }));
    this.tiles.set(b.name, t);
    return t;
  }
  show(m) {
    const step = m.step, lit = step ? step.lit : [], names = new Set(lit.filter((p) => /^(block|out):/.test(p)).map((p) => p.split(":")[1])), pins = new Set(lit.filter((p) => p.startsWith("pin:")).map((p) => p.slice(4)));
    const number = (lit.find((p) => p.startsWith("interrupt:")) || "").split(":")[1], irq = number ? this.ground.interrupts[number] : null;
    const inStory = new Set(m.steps.flatMap((s) => s.lit.filter((p) => p.startsWith("block:")).map((p) => p.slice(6))));
    const holds = m.steps.flatMap((s) => s.lit.filter((p) => p.startsWith("pin:")).map((p) => p.slice(4)));
    // the blocks this firmware uses, those of the story first; the others are only counted
    const used = this.ground.blocks.filter((b) => m.often["block:" + b.name] || inStory.has(b.name) || holds.some((p) => b.pins.includes(p)) || names.has(b.name));
    const key = used.map((b) => b.name).join();
    if (key !== this.key) { this.key = key; this.list.replaceChildren(...used.map((b) => this.tile(b).el)); this.rest.textContent = this.ground.blocks.length > used.length ? `${this.ground.blocks.length - used.length} more blocks, not in use` : ""; }
    this.now = null;
    for (const b of used) {
      const t = this.tile(b), mine = names.has(b.name) || irq && irq.blocks.includes(b.name) || !names.size && [...pins].some((p) => b.pins.includes(p));
      t.el.classList.toggle("here", mine);
      t.rate.textContent = m.often["block:" + b.name] ? often(m.often["block:" + b.name]) : "";
      for (const [p, e] of t.pins) e.classList.toggle("here", pins.has(p) || mine && step.set && step.set[`pin:${p}`] != null);
      t.say.textContent = mine && step ? plain(step.say.replace(b.name + ".", "")) : "";
      if (mine && step.code) this.now = { t, way: step.kind };
    }
    this.doing.textContent = step && step.code ? step.code.chain[0][0] : "";
    const n = step && step.code && step.code.interrupt;
    this.irq.textContent = irq ? `breaks off for ${irq.name}` : n ? `in interrupt ${(this.ground.interrupts[n] || {}).name || n}` : "";
    this.cpu.classList.toggle("here", !!(step && (step.code || irq)));
    this.reveal();
    this.link();
  }
  // the block at work comes into view where they don't all fit
  reveal() {
    const el = this.list.querySelector(".here");
    if (!el || !this.body.clientHeight) return;
    const r = this.body.getBoundingClientRect(), b = el.getBoundingClientRect();
    if (b.bottom > r.bottom - 8) this.body.scrollTop += Math.min(b.bottom - r.bottom + 8, b.top - r.top - 8);
    else if (b.top < r.top + 8) this.body.scrollTop += b.top - r.top - 8;
  }
  link() {
    this.wires.style.height = 0;
    const { left, top } = this.body.getBoundingClientRect(), c = this.cpu.getBoundingClientRect(), high = this.body.scrollHeight;
    const r = { left, top: top - this.body.scrollTop };           // where what is scrolled begins
    this.wires.style.height = `${high}px`;
    this.wires.setAttribute("viewBox", `0 0 ${this.body.clientWidth} ${high}`);
    this.wires.replaceChildren(...[...this.list.children].map((el) => {
      const b = el.getBoundingClientRect(), y = b.top + b.height / 2 - r.top, x1 = b.right - r.left, x2 = c.left - r.left, now = this.now && this.now.t.el === el;
      return h("svg:g", { class: now ? "here" : null }, h("svg:path", { d: `M${x1} ${y}H${x2}` }), now ? h("svg:path", { class: "tip", d: this.now.way === "write" ? `M${x1 + 1} ${y}l9 -5v10z` : `M${x2 - 1} ${y}l-9 -5v10z` }) : null);
    }));
  }
}
