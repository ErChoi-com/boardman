"use strict";
/* Arranging the page: add an element, move and size it, name it, join it to something else, set what it has, take it away.
   Each change goes to the server, which keeps the arrangement (and its undo) and sends back the whole of it. */
Bench.arranging = (() => {
  const { h, call, complain } = Bench, $ = (id) => document.getElementById(id);
  const ON = () => document.body.classList.contains("arranging"), HOLD_PX = 4;
  let chosen = null, moving = false, offered = null, panel = null, typing = 0;

  const place = (cfg) => Bench.narrow() ? cfg.phone : cfg.at;
  const placeKey = () => Bench.narrow() ? "phone" : "at";
  const columns = () => Bench.narrow() ? Bench.desk.phone_columns : Bench.desk.columns;
  const find = (id) => Bench.desk.elements.find((e) => e.id === id);

  let line = Promise.resolve();
  function edit(...steps) {             // one after another, in the order made
    return line = line.then(async () => {
      try { const d = await call("/api/desk", { edit: steps }); await Bench.load(d); return d.touched; } catch (e) { complain(e); await Bench.load(); return []; }
    });
  }

  // ---- handles on the elements
  function dress() {
    for (const { el, cfg } of Bench.shown.values()) {
      el.querySelector(".cover")?.remove(); el.querySelector(".corner")?.remove(); el.classList.toggle("chosen", ON() && cfg.id === chosen);
      if (!ON() || cfg.dock) continue;
      const cover = h("button", { class: "cover", "aria-label": `${cfg.title || cfg.kind}: choose, drag to move`, "aria-pressed": cfg.id === chosen });
      const corner = h("div", { class: "corner", title: "Drag to size" });
      cover.addEventListener("click", () => choose(cfg.id));
      cover.addEventListener("keydown", (e) => {
        const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
        if (d) { e.preventDefault(); nudge(cfg.id, d, e.shiftKey); }
        if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); remove(cfg.id); }
      });
      drag(cover, cfg.id, false); drag(corner, cfg.id, true);
      el.append(cover, corner);
    }
  }
  function nudge(id, [dx, dy], sizes) {
    const cfg = find(id), [x, y, w, hh] = place(cfg), least = Bench.desk.kinds[cfg.kind]?.least || [1, 1];
    const to = sizes ? [x, y, Math.max(w + dx, least[0]), Math.max(hh + dy, least[1])] : [x + dx, y + dy, w, hh];
    if (to[0] < 0 || to[1] < 0 || to[0] + to[2] > columns()) return;
    edit({ change: id, [placeKey()]: to }).then(() => Bench.shown.get(id)?.el.querySelector(".cover")?.focus());
  }
  function drag(node, id, sizes) {
    node.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault(); e.stopPropagation(); node.setPointerCapture(e.pointerId);
      const desk = $("desk"), cfg = find(id), start = place(cfg), el = Bench.shown.get(id).el, least = Bench.desk.kinds[cfg.kind]?.least || [1, 1], n = columns();
      const gap = 8, cell = (desk.clientWidth + gap) / n, row = 36 + gap, x0 = e.clientX, y0 = e.clientY + scrollY;
      let ghost = null, to = start, edge = 0, last = e;
      const follow = (ev) => {
        last = ev;
        const dx = ev.clientX - x0, dy = ev.clientY + scrollY - y0;
        if (!ghost && Math.hypot(dx, dy) < HOLD_PX) return;
        if (!ghost) { moving = true; ghost = h("div", { class: "ghost" }); desk.append(ghost); el.classList.add("moving"); }
        const cx = Math.round(dx / cell), cy = Math.round(dy / row), [x, y, w, hh] = start;
        const wide = Math.min(least[0], n);
        to = sizes ? [x, y, Bench.clamp(w + cx, wide, n - x), Math.max(hh + cy, least[1])] : [Bench.clamp(x + cx, 0, n - w), Math.max(0, y + cy), w, hh];
        ghost.style.gridArea = `${to[1] + 1}/${to[0] + 1}/span ${to[3]}/span ${to[2]}`;
        if (sizes) el.style.gridArea = ghost.style.gridArea; else el.style.transform = `translate(${dx}px,${dy}px)`;
      };
      const roll = () => {              // near the window's edge the page goes along
        const y = last.clientY, d = y < 50 ? -10 : y > innerHeight - 50 ? 10 : 0;
        if (d && moving) { scrollBy(0, d); follow(last); }
        edge = requestAnimationFrame(roll);
      };
      edge = requestAnimationFrame(roll);
      const done = (ev) => {
        cancelAnimationFrame(edge);
        node.removeEventListener("pointermove", follow); node.removeEventListener("pointerup", done); node.removeEventListener("pointercancel", done);
        el.classList.remove("moving"); el.style.transform = ""; ghost?.remove();
        const was = moving; moving = false;
        if (was && ev.type === "pointerup" && String(to) !== String(start)) edit({ change: id, [placeKey()]: to }); else Bench.put(Bench.shown.get(id));
        if (was) node.addEventListener("click", (c) => c.stopImmediatePropagation(), { capture: true, once: true }), setTimeout(() => choose(id), 0);
      };
      node.addEventListener("pointermove", follow); node.addEventListener("pointerup", done); node.addEventListener("pointercancel", done);
    });
  }

  // ---- the panel at the side: what an element is, or what can be added
  function open(what) { panel = what; $("side").hidden = !what; if (!what) $("side").replaceChildren(); }
  function shut() { chosen = null; dress(); if (ON() && !Bench.narrow()) return palette(); open(null); }      // on a wide page the panel stays, so that nothing jumps
  const close = () => panel === "add" && !Bench.narrow() ? null : h("button", { class: "shut", text: "Close", onclick: shut });
  function choose(id) {
    chosen = id; dress(); open("element"); inspect();
    if (Bench.narrow() && !find(id)?.dock) Bench.shown.get(id)?.el.scrollIntoView({ block: "start", behavior: "smooth" });      // the panel covers the lower half
  }
  async function offers(fresh) { if (!offered || fresh) offered = await call("/api/offered"); return offered; }

  function picker(slot, b, now, change) {        // what a slot can be joined to, in groups; anything else can be typed
    const takes = offered.offered.filter((o) => b.takes.includes(o.type) && (b.way === "out" || o.way !== "out"));
    const groups = {};
    for (const o of takes) (groups[o.group] ||= []).push(o);
    const known = !now || takes.some((o) => o.to === now);
    const sel = h("select", { "aria-label": b.label, onchange: (e) => { if (e.target.value === "\u0000") { sel.replaceWith(typed(now, change)); return; } change(e.target.value || null); } },
      h("option", { value: "", text: "Nothing", selected: !now }), known ? null : h("option", { value: now, text: now, selected: true }),
      Object.entries(groups).map(([g, list]) => h("optgroup", { label: g }, list.map((o) => h("option", { value: o.to, selected: o.to === now, text: `${o.title}  (${o.to.replace(/^[a-z]+:/, "")})` + (o.live ? "" : ", circuit only") })))),
      h("option", { value: "\u0000", text: "Type an address…" }));
    return sel;
  }
  const typed = (now, change) => { const e = h("input", { value: now || "", placeholder: "var:speed:f32", "aria-label": "Address", onchange: (ev) => change(ev.target.value.trim() || null) }); setTimeout(() => e.focus()); return e; };
  function field(name, p, now, change) {
    if (p.type === "bool") return h("label", { class: "check" }, h("input", { type: "checkbox", checked: now ?? p.default, onchange: (e) => change(e.target.checked) }), p.label);
    if (p.type === "choice") return h("label", { text: p.label }, h("select", { onchange: (e) => change(e.target.value) }, p.choices.map((c) => h("option", { value: c, text: c, selected: c === (now ?? p.default) }))));
    if (p.type === "colour") return h("label", {}, p.label + " ", h("input", { type: "color", value: now ?? p.default ?? "#ffffff", onchange: (e) => change(e.target.value) }));
    return h("label", { text: p.label }, h("input", { type: p.type === "number" ? "number" : "text", step: "any", value: now ?? p.default ?? "", placeholder: p.type === "number" ? "by itself" : "",
      onchange: (e) => change(e.target.value === "" ? p.type === "text" && p.default != null ? "" : null : p.type === "number" ? +e.target.value : e.target.value) }));
  }
  async function inspect() {
    const side = $("side"), id = chosen, cfg = find(id);
    if (!cfg) return shut();
    const k = Bench.desk.kinds[cfg.kind];
    try { await offers(); } catch (e) { complain(e); return; }
    if (chosen !== id || panel !== "element") return;
    const top = side.dataset.of === id ? side.scrollTop : 0;
    side.dataset.of = id;
    const step = (s) => edit({ change: id, ...s });
    const parts = [close(), h("h2", { text: k ? k.title : cfg.kind }), h("p", { text: cfg.wrong || k?.about })];
    if (k) {
      parts.push(h("label", { text: "Name" }, h("input", { value: cfg.title, maxlength: 80, onchange: (e) => step({ title: e.target.value }) })));
      for (const [slot, b] of Object.entries(k.bind)) {
        parts.push(h("h3", { text: b.label }));
        if (!b.many) { const w = cfg.bind[slot]; parts.push(picker(slot, b, typeof w === "string" ? w : w?.to, (to) => step({ bind: { [slot]: to } }))); continue; }
        const list = (cfg.bind[slot] || []).map((w) => typeof w === "string" ? { to: w } : w);
        const save = (l) => step({ bind: { [slot]: l.length ? l : null } });
        list.forEach((w, i) => parts.push(h("div", { class: "wire" },
          picker(slot, b, w.to, (to) => save(to ? list.map((x, j) => j === i ? { to } : x) : list.filter((_, j) => j !== i))),
          h("button", { text: "Remove", onclick: () => save(list.filter((_, j) => j !== i)) }),
          h("input", { class: "small", value: w.label || "", placeholder: Bench.desk.joined[w.to]?.title || "Its name here", maxlength: 40, "aria-label": "Its name here", onchange: (e) => save(list.map((x, j) => j === i ? { ...x, label: e.target.value } : x)) }))));
        parts.push(h("label", { text: "Add one more" }, picker(slot, b, null, (to) => to && save([...list, { to }]))));
      }
      const props = Object.entries(k.props);
      if (props.length) parts.push(h("h3", { text: "Settings" }), h("div", { class: "pair" }, props.map(([n, p]) => field(n, p, cfg.props[n], (v) => step({ props: { [n]: v } })))));
    }
    parts.push(h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!cfg.dock, onchange: (e) => { const dock = e.target.checked; if (dock) Bench.showTab(id); step({ dock }).then(() => dock && Bench.showTab(id)); } }), "A tab in the strip at the bottom"));
    const [x, y, w, hh] = place(cfg), sized = (dx, dy) => h("button", { text: { "1,0": "Wider", "-1,0": "Narrower", "0,1": "Taller", "0,-1": "Shorter" }[`${dx},${dy}`], onclick: () => nudge(id, [dx, dy], true) });
    if (!cfg.dock) parts.push(h("h3", { text: `Size: ${w} × ${hh}` }), h("div", { class: "sizes" }, sized(1, 0), sized(-1, 0), sized(0, 1), sized(0, -1)));
    parts.push(h("div", { class: "buttons" }, h("button", { text: "Copy", onclick: () => { const { id: _, at, phone, wrong, ...rest } = cfg; edit({ add: { ...rest, at: [at[0], at[1] + at[3], at[2], at[3]] } }).then((t) => t[0] && choose(t[0])); } }), h("button", { class: "danger", text: "Delete", onclick: () => remove(id) })));
    side.replaceChildren(...parts); side.scrollTop = top;
  }
  function remove(id) { edit({ remove: id }); shut(); }

  async function palette() {
    chosen = null; dress();
    const side = $("side"), again = panel === "add"; delete side.dataset.of; open("add");
    if (!again) side.replaceChildren(close() || "", h("h2", { text: "Add" }), h("p", { text: "Looking at the board and its firmware…" }));
    let o; try { o = await offers(true); } catch (e) { complain(e); return; }
    if (panel !== "add") return;
    const all = (e) => Object.values(e.bind).flat().map((w) => typeof w === "string" ? w : w.to);
    const there = (e) => Bench.desk.elements.some((x) => x.kind === e.kind && (!all(e).length || all(x).some((a) => all(e).includes(a))));
    const fresh = o.fitting.filter((e) => !there(e));
    const add = (e) => async () => { const t = await edit({ add: e }); if (t[0]) { if (find(t[0]).dock) return Bench.showTab(t[0]); choose(t[0]); Bench.shown.get(t[0])?.el.scrollIntoView({ block: "center", behavior: "smooth" }); } };
    const pick = (title, about, e) => h("button", { class: "pick", onclick: add(e) }, h("b", { text: title }), h("span", { text: about }));
    const parts = [close(), h("h2", { text: "Add" })];
    if (fresh.length) parts.push(h("h3", { text: "Also fits this board and program" }), ...fresh.map(({ size, ...e }) => pick(e.title, Bench.desk.kinds[e.kind].title + (all(e)[0] ? ` on ${all(e).slice(0, 3).join(", ")}` : ""), e)));
    const groups = {}, unfolded = new Set([...side.querySelectorAll("details[open]")].map((d) => d.dataset.group));
    for (const k of Object.values(Bench.desk.kinds)) (groups[k.group] ||= []).push(k);
    for (const [g, list] of Object.entries(groups).sort((a, b) => ["Inputs", "Displays", "Tools"].indexOf(a[0]) - ["Inputs", "Displays", "Tools"].indexOf(b[0]))) parts.push(h("details", { "data-group": g, open: unfolded.has(g) || !fresh.length && g === "Inputs" }, h("summary", { text: `${g} (${list.length})` }), list.sort((a, b) => a.title < b.title ? -1 : 1).map((k) => pick(k.title, k.about, { kind: k.kind }))));
    const top = again ? side.scrollTop : 0;
    side.replaceChildren(...parts.filter(Boolean)); side.scrollTop = top;
  }

  // ---- the buttons
  function toggle(on) {
    document.body.classList.toggle("arranging", on); $("arrange").setAttribute("aria-pressed", on); $("arrange").textContent = on ? "Done" : "Arrange"; $("tools").hidden = !on; Bench.putAll();
    if (on) { offered = null; dress(); paintSaved(); }
    shut();
  }
  function paintSaved() { $("saved").textContent = Bench.desk.saved ? `Saved in ${Bench.desk.file}` : "Not changed yet. Your first change is saved beside the board."; }
  $("arrange").onclick = () => toggle(!ON());
  $("add").onclick = palette;
  $("undo").onclick = () => edit({ undo: true }); $("redo").onclick = () => edit({ redo: true });
  $("again").onclick = () => call("/api/desk", { suggest: true }).then((d) => { shut(); return Bench.load(d); }).catch(complain);
  addEventListener("keydown", (e) => {
    if (!ON() || /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName)) return;
    if (e.key === "Escape") panel === "element" ? shut() : toggle(false);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); edit({ [e.shiftKey ? "redo" : "undo"]: true }); }
  });
  return {
    busy: () => moving,
    tab(id) { if (ON() && find(id)) choose(id); },
    loaded() { if (!ON()) return; dress(); paintSaved(); if (panel === "element") inspect(); else if (panel === "add") palette(); },
  };
})();
