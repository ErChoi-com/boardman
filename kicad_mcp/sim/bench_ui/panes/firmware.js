/* The firmware: the source with the line at work, the calls that led there, and what the line did. */
import { h, often } from "/inside.js";

export default class {
  constructor({ body, side, file, get }, ground) {
    Object.assign(this, { side, file, get, ground, texts: new Map(), shown: null });
    this.path = h("div", { class: "path" });
    this.code = h("div", { class: "code", tabindex: 0, "aria-label": "Source" });
    side.textContent = ground.name;
    body.append(this.path, this.code);
  }
  has(step) { return !!step.code; }
  async text(name) {
    if (!this.texts.has(name)) this.texts.set(name, this.get(this.file(name)).then((r) => r.text()).catch(() => null));
    return this.texts.get(name);
  }
  // no code to show: which functions work with the chip, and how much
  idle(use) {
    const rows = Object.entries(use).filter(([k]) => k.startsWith("function:")).sort((a, b) => b[1] - a[1]).slice(0, 14);
    this.shown = null;
    this.path.replaceChildren(h("span", { text: rows.length ? "Functions at work on the chip's blocks" : "No function is at work on the chip's blocks" }));
    this.code.classList.remove("past");
    this.code.replaceChildren(h("table", {}, rows.map(([k, n]) => h("tr", {}, h("td", { text: k.slice(9) }), h("td", { text: often(n) })))));
  }
  async show(m) {
    // at a step of the circuit or the chip: the code before it, dimmed
    const step = m.steps.slice(0, m.at + 1).findLast((s) => s.code), code = step && step.code;
    if (!code) return this.idle(m.often);
    this.code.classList.toggle("past", step !== m.step);
    const calls = [...code.chain, ...(code.callers || []).flat()].filter((c, i) => !i || !c[0].startsWith("0x")).reverse(), n = code.interrupt, [, name, line] = code.chain[0];
    this.path.replaceChildren(...(n ? [h("em", { text: (this.ground.interrupts[n] || {}).name || `interrupt ${n}` })] : []), ...calls.map((c, i) => h("span", { class: i === calls.length - 1 ? "here" : null, title: c[1] ? `${c[1]}:${c[2]}` : null, text: c[0] })));
    const mine = this.turn = {}, text = name ? await this.text(name) : null;
    if (mine !== this.turn) return;
    if (text == null) { this.shown = null; return this.code.replaceChildren(h("p", { text: name ? `${name}, line ${line}: its source isn't on this computer.` : "Its source line isn't known: the ELF has no debug information for it." })); }
    const other = this.shown !== name;
    if (other) {
      this.shown = name;
      this.code.replaceChildren(h("div", { class: "file", text: name }), ...text.split("\n").map((t, i) => { const at = t.search(/\/\/|\/\*|^\s*\*/); return h("div", { class: "line", "data-n": i + 1 }, at < 0 ? t || " " : [t.slice(0, at), h("i", { text: t.slice(at) })]); }));
    }
    for (const e of this.code.querySelectorAll(".here,.also,.did")) { if (e.classList.contains("did")) e.remove(); else e.classList.remove("here", "also"); }
    const row = (k) => this.code.querySelector(`[data-n="${k}"]`);
    for (const e of step.events || []) if (e[2] && e[2][0] === name) row(e[2][1])?.classList.add("also");
    const here = row(line);
    if (!here) return;
    here.classList.add("here"); here.classList.remove("also");
    here.after(h("div", { class: "did", text: step.say }));
    this.code.scrollTo({ top: here.offsetTop - this.code.clientHeight * .42, behavior: other || matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth" });
  }
}
