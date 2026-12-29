"use strict";
/* The page of one HTML file that anyone can open: a board's own elements, worked by hand, with its recorded runs behind them instead of a
   running bench. The elements (elements/<kind>.js) and the inside view (inside.js) are the bench's and don't know the difference. */
const Bench = (() => {
  const $ = (id) => document.getElementById(id), { h, figure } = Stage, kinds = {}, views = [], own = new Set();       // own: the addresses that an element has a button for
  let told = null, board = null, changed = true, pending = null;

  // both values of a stick come one after the other: they are given together
  function send(to, value) {
    if (!pending) { pending = {}; queueMicrotask(() => { const values = pending; pending = null; try { board.give(values); complain(""); } catch (e) { complain(e.message); } }); }
    pending[to] = value;
  }
  function complain(text) { if ($("note").textContent !== text) $("note").textContent = text; }
  const letter = (to) => { const b = told.plan.buttons.find((x) => `button:${x.id}` === to); return b && /^[a-z0-9]$/i.test(b.label || "") ? b.label : ""; };

  function build(cfg) {
    const k = told.desk.kinds[cfg.kind], body = h("div", { class: "body" }), me = Stage.handle(cfg, told.desk, {
      plan: told.plan, url: (path) => board.url(path), send, read: (to) => board.read(to), given: () => undefined, series: () => undefined, index: () => -1,
      now: () => board.t(), end: () => board.t(), look() {}, follow: () => true, mode: () => told.mode, running: () => true });
    const press = me.press;
    me.press = (node, to, how) => { own.add(to); return press(node, to, { key: letter(to), ...how }); };
    $("elements").append(h("section", { class: "el" + (kinds[k.draws].bare ? " bare" : ""), "data-kind": cfg.kind, "aria-label": cfg.title || k.title }, kinds[k.draws].bare ? null : h("header", {}, h("h2", { text: cfg.title || k.title })), body));
    views.push(kinds[k.draws].draw(body, me) || {});
  }
  // what no element has something for
  function plain(c) {
    if (c.places.length === 1) {
      const node = h("button", { text: `${c.name} (hold)` }), press = Stage.press(send, node, c.addresses[0]);
      views.push({ show: () => press.show(c.place) });
      return node;
    }
    const all = [null, ...c.places].sort((a, b) => (a ? a.at : c.rest)[0] - (b ? b.at : c.rest)[0]), input = h("input", { type: "range", min: 0, max: all.length - 1, value: all.indexOf(null) });
    input.addEventListener("input", () => { const p = all[+input.value]; c.addresses.forEach((a, i) => send(a, (p ? p.at : c.rest)[i])); });
    return h("label", {}, c.name, input);
  }

  // ---- what is on show, in words
  function about() {
    const off = told.rest.look.now["circuit:engine"]?.error, many = board.controls.filter((c) => c.places.length > 1);
    const facts = [
      "Nothing is simulated in this page. Each control was worked in the real simulation, once, and what the firmware, the chip and the circuit did was kept. You see that run again, at the speed it had.",
      "Each control was worked on its own, from rest. So one that you hold is let go when you take another: what two of them do together was not recorded.",
      ...many.map((c) => `${c.name} was recorded at ${c.places.length + 1} positions, its middle included. It goes to the nearest of them, by way of its middle.`),
      told.rest.look.ideal ? "The firmware ran on ideal levels: this board's circuit was not part of the simulation." : null,
      off && off.volts != null ? `The circuit ran compiled. In a trial against ngspice it was at most ${figure(+off.volts.toPrecision(2), "V")} and ${figure(+off.amps.toPrecision(2), "A")} off once settled${off.peak_volts != null ? `, and ${figure(+off.peak_volts.toPrecision(2), "V")} within a jump` : ""}.` : null,
      ...told.plan.not_simulated ];
    return facts.filter(Boolean).map((text) => h("li", { text }));
  }

  function frame() {
    if (board.tick() || changed) { changed = false; for (const v of views) v.show?.(); }
    requestAnimationFrame(frame);
  }
  async function start() {
    if (!globalThis.DecompressionStream) throw new Error("This browser is too old for this page: it can't unpack the recording. A newer one can.");
    told = await Recording.unpacked($("data").textContent);
    $("data").remove();
    board = globalThis.Recorded = new Recording(told);
    api.plan = told.plan; api.mode = told.mode;
    for (const cfg of told.desk.elements) build(cfg);
    const more = board.controls.filter((c, i) => !(told.controls[i].shown && (own.has(c.addresses[0]) || !c.addresses[0].startsWith("button:"))));
    $("more").append(...more.map(plain));
    if (told.plan.buttons.some((b) => letter(`button:${b.id}`))) $("keys").textContent = "On a keyboard, a letter presses the button of that name.";
    $("about").append(...about());
    frame();
  }
  const api = { ...Stage, element: (kind, how) => { kinds[kind] = how; }, start, complain, narrow: () => innerWidth < 900, touch: () => { changed = true; }, plan: null, mode: "" };
  return api;
})();
