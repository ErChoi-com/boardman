"use strict";
/* The bench's page: it asks the server what changed, keeps what every joined address did over time, and shows each element
   the values of the moment on show. An element's own drawing is in elements/<kind>.js, which calls Bench.element(). */
const Bench = (() => {
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const NARROW = 760, KEEP_LIVE_S = 120, POLL_MS = 60, SEND_MS = 40, LIVE = "live", CIRCUIT = "circuit";
  const kinds = {};                     // kind -> how to draw it
  const shown = new Map();              // element's id -> what is on the page for it
  const series = new Map();             // address -> {t: [], v: []}, each change
  let desk = null, plan = null, run = { mode: LIVE, t: 0 }, after = 0, mode = LIVE, starts = 0, lastT = 0, changed = true;
  const head = { follow: true, playing: false, t: 0, end: 0 };         // the moment on show, when it isn't the latest; end: the latest there was when one began to look back
  const strip = Object.assign({ open: true, tab: "", high: 0 }, stored());   // the strip at the bottom, as this browser left it

  // ---- small helpers the elements use too
  function h(tag, attrs, ...children) {
    const e = tag.startsWith("svg:") ? document.createElementNS(SVG, tag.slice(4)) : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "text") e.textContent = v; else e.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c != null) e.append(c);
    return e;
  }
  const s = (tag, attrs, ...children) => h("svg:" + tag, attrs, ...children);
  const clamp = (x, a, b) => Math.min(Math.max(x, a), b);
  function figure(x, unit) {            // a number as people read it: at most four figures
    if (x == null || typeof x !== "number" || !isFinite(x)) return "–";
    const a = Math.abs(x);
    let n = x, u = unit || "";
    if ((u === "V" || u === "A") && a > 0 && a < 1) { n = x * 1000; u = "m" + u; }
    if ((u === "V" || u === "A") && a > 0 && a < 1e-3) { n = x * 1e6; u = "µ" + unit; }
    const b = Math.abs(n);
    const text = Number.isInteger(n) ? String(n) : String(+n.toFixed(b >= 1000 ? 0 : b >= 100 ? 1 : b >= 10 ? 2 : 3));
    return text + (u ? (u === "%" || u.startsWith("°") ? "" : " ") + u : "");
  }
  // the least a curve's height stands for: a hundredth of the signal's range, so that a hair's breadth isn't drawn as a cliff
  const least = (is, lo, hi) => Math.max((is.max != null && is.min != null ? is.max - is.min : 0) * .01, Math.max(Math.abs(lo), Math.abs(hi)) * .01, 1e-9);
  const last = (v) => Array.isArray(v) ? v[0] : v;
  const turn = (cx, cy, r, deg) => [cx + r * Math.sin(deg * Math.PI / 180), cy - r * Math.cos(deg * Math.PI / 180)];
  function arc(cx, cy, r, from, to) {
    const [x1, y1] = turn(cx, cy, r, from), [x2, y2] = turn(cx, cy, r, to);
    return `M${x1} ${y1}A${r} ${r} 0 ${Math.abs(to - from) > 180 ? 1 : 0} ${to > from ? 1 : 0} ${x2} ${y2}`;
  }

  // ---- talking to the server
  async function call(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || r.statusText);
    return j;
  }
  let trouble = "", troubleAt = 0;
  function complain(e) { trouble = e && e.message || String(e); troubleAt = Date.now(); paintTrouble(); }
  function paintTrouble() {
    const all = [...(Date.now() - troubleAt < 8000 && trouble ? [trouble] : []), ...(run.failed ? [`The circuit can't run: ${run.failed}`] : []), ...(run.errors || [])];
    const text = all.join("\n");
    if ($("trouble").textContent !== text) $("trouble").textContent = text;
  }
  // inputs go one after another; of a dragged one only its newest value waits, a press and its release both arrive
  let waiting = [], sending = false;
  const given = new Map();              // what was just given and no sample tells of yet: a paused board stands still, its knobs don't
  function send(to, value) {
    const i = waiting.findIndex((w) => w.to === to);
    if (i >= 0 && typeof value !== "boolean" && typeof waiting[i].value === "number" && typeof value === "number" && !to.startsWith("turn:")) waiting[i].value = value;
    else waiting.push({ to, value });
    if (!head.follow) latest();
    if (!to.startsWith("turn:")) { given.set(to, { value, sent: false }); changed = true; }
    pump();
  }
  async function pump() {
    if (sending) return;
    sending = true;
    while (waiting.length) {
      const values = {};
      while (waiting.length && !(waiting[0].to in values)) { const w = waiting.shift(); values[w.to] = w.value; }
      const since = performance.now();
      try { await call("/api/act", { do: "give", values }); } catch (e) { complain(e); for (const to of Object.keys(values)) given.delete(to); }
      for (const to of Object.keys(values)) if (given.get(to)?.value === values[to]) given.get(to).sent = true;
      await new Promise((r) => setTimeout(r, Math.max(0, SEND_MS - (performance.now() - since))));
    }
    sending = false;
  }
  const act = (body) => call("/api/act", body).catch(complain);

  // ---- what happened, and when
  function note(to, t, v) {
    let q = series.get(to);
    if (!q) series.set(to, q = { t: [], v: [], lo: Infinity, hi: -Infinity });
    q.t.push(t); q.v.push(v);
    if (typeof last(v) !== "object") { q.lo = Math.min(q.lo, Array.isArray(v) ? v[1] : +v); q.hi = Math.max(q.hi, Array.isArray(v) ? v[2] : +v); }
  }
  function forget() { series.clear(); given.clear(); head.follow = true; head.playing = false; for (const e of shown.values()) e.view?.clear?.(); }
  function index(q, t) {                // of the last change at or before t
    let a = 0, b = q.t.length;
    while (a < b) { const m = (a + b) >> 1; if (q.t[m] <= t + 1e-12) a = m + 1; else b = m; }
    return a - 1;
  }
  const moment = () => head.follow ? lastT : head.t, end = () => head.follow ? lastT : head.end;
  function look(t) { if (head.follow) head.end = lastT; head.follow = head.playing = false; head.t = clamp(t, 0, head.end); changed = true; paintRun(); }
  function read(to) {
    if (head.follow && !to.startsWith("pin:") && typeof given.get(to)?.value !== "object" && given.has(to)) return given.get(to).value;
    const q = series.get(to);
    if (!q || !q.t.length) return undefined;
    const i = head.follow ? q.t.length - 1 : index(q, head.t);
    return i < 0 ? undefined : q.v[i];
  }
  function take(r) {
    if (r.mode !== mode || r.starts != null && r.starts !== starts || r.t < lastT - 1e-4) { forget(); lastT = 0; }
    mode = r.mode; starts = r.starts ?? 0;
    if (r.whole) {
      forget();
      for (const [uart, text] of Object.entries(r.text || {})) if (text) note("text:" + uart, r.samples[0][0], text);
    }
    for (const [t, now] of r.samples) for (const [to, v] of Object.entries(now)) note(to, t, v);
    if (r.samples.length) { changed = true; for (const [to, g] of given) if (g.sent) given.delete(to); }
    lastT = Math.max(r.t, r.samples.length ? r.samples[r.samples.length - 1][0] : 0);
    if (mode === LIVE && lastT > KEEP_LIVE_S) for (const q of series.values()) {
      const old = index(q, lastT - KEEP_LIVE_S);
      if (old > 2000) { q.t.splice(0, old); q.v.splice(0, old); }
    }
    after = r.seq;
  }
  async function poll() {
    try {
      const r = await call(`/api/samples?after=${after}&mode=${mode}`);
      const was = run;
      run = r;
      if (JSON.stringify(was.given) !== JSON.stringify(r.given)) changed = true;
      take(r);
      if (desk && r.rev !== desk.rev && !Bench.arranging?.busy()) await load();
      else if (was.mode !== r.mode || was.state !== r.state && r.mode === CIRCUIT) { await load(); }
      if (trouble.startsWith("The bench doesn't answer")) trouble = "";
    } catch (e) { complain("The bench doesn't answer: " + (e.message || e)); }
    paintRun(); paintTrouble();
    setTimeout(poll, POLL_MS);
  }

  // ---- the elements
  function element(kind, how) { kinds[kind] = how; }
  const files = {};
  function code(kind) {                 // each kind's file is fetched once, when the page first has one
    return files[kind] ||= new Promise((ok) => {
      const e = h("script", { src: `/elements/${kind}.js`, onload: ok, onerror: ok });
      document.head.append(e);
    });
  }
  const narrow = () => window.innerWidth <= NARROW;
  function wires(cfg, slot) {
    const v = cfg.bind?.[slot];
    return (v == null ? [] : Array.isArray(v) ? v : [v]).map((w) => {
      w = typeof w === "string" ? { to: w } : w;
      const is = desk.joined[w.to] || { type: "none", title: w.to, wrong: "not on this board" };
      return { ...w, is, label: w.label || is.title };
    });
  }
  function handle(cfg) {                // what an element's drawing gets to work with
    const k = desk.kinds[cfg.kind];
    const props = {};
    for (const [n, p] of Object.entries(k.props)) props[n] = cfg.props?.[n] ?? p.default;
    return {
      cfg, props, plan, wires: (slot) => wires(cfg, slot), wire: (slot) => wires(cfg, slot)[0],
      send, read, given: (to) => given.has(to) ? given.get(to).value : run.given?.[to], last: (to) => last(read(to)), series: (to) => series.get(to), index, now: moment, end, look, follow: () => head.follow, mode: () => mode, running: () => run.running,
      // a slot's range and unit: what is set on the element, else what the signal says
      range: (slot = "value") => {
        const is = wires(cfg, slot)[0]?.is || {};
        return { min: props.min ?? is.min ?? 0, max: props.max ?? is.max ?? 100, unit: props.unit ?? is.unit ?? "" };
      },
      // presses that work with mouse, touch and keyboard, several at a time
      press(node, to, { latch = false, key = "" } = {}) {
        let down = false, seen = false, since = 0, finger = false;  // down: by us; seen: what the board says, which comes a moment later
        const paint = () => { node.classList.toggle("down", down || seen); node.setAttribute("aria-pressed", down || seen); };
        const set = (on) => { if (on === down) return; down = on; since = performance.now(); if (!on) seen = false; paint(); send(to, on); };
        node.classList.add("press"); node.setAttribute("role", "button"); node.setAttribute("tabindex", "0");
        node.addEventListener("pointerdown", (e) => {
          if (e.button) return;
          e.preventDefault(); node.classList.add("by-hand"); node.focus({ preventScroll: true });
          if (latch || e.shiftKey || node.dataset.held) { const on = !down; set(on); node.dataset.held = on && !latch ? "1" : ""; if (!node.dataset.held) delete node.dataset.held; return; }
          node.setPointerCapture(e.pointerId); finger = true; set(true);
          const up = () => { finger = false; node.removeEventListener("pointerup", up); node.removeEventListener("pointercancel", up); set(false); };
          node.addEventListener("pointerup", up); node.addEventListener("pointercancel", up);
        });
        const mine = (e) => e.key === " " || e.key === "Enter";
        node.addEventListener("keydown", (e) => { node.classList.remove("by-hand"); if (mine(e) && !e.repeat) { e.preventDefault(); latch ? set(!down) : set(true); } });
        node.addEventListener("keyup", (e) => { if (mine(e) && !latch) set(false); });
        node.addEventListener("blur", () => { if (!latch && !finger && !node.dataset.held) set(false); });      // a second finger on another key takes the focus, not the press
        if (key) keys.push({ key: key.toLowerCase(), node, set, latch, down: () => down });
        return { show: (on) => { seen = !!on; if (latch && performance.now() - since > 400) down = seen; paint(); } };
      },
      // a drag from anywhere on the node: move(x, y) in its own pixels, end() at the end
      drag(node, move, end) {
        node.classList.add("drag");
        node.addEventListener("pointerdown", (e) => {
          if (e.button) return;
          e.preventDefault(); node.setPointerCapture(e.pointerId); node.dataset.dragged = "1";
          const at = (ev) => { const b = node.getBoundingClientRect(); move(ev.clientX - b.left, ev.clientY - b.top, b.width, b.height, ev); };
          const up = () => { for (const n of ["pointermove", "pointerup", "pointercancel"]) node.removeEventListener(n, n === "pointermove" ? at : up); delete node.dataset.dragged; end?.(); };
          node.addEventListener("pointermove", at); node.addEventListener("pointerup", up); node.addEventListener("pointercancel", up);
          at(e);
        });
      },
    };
  }
  let keys = [];
  function onKey(e, on) {
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName) || e.ctrlKey || e.metaKey || e.altKey || e.repeat || document.body.classList.contains("arranging")) return;
    for (const k of keys) if (k.key === e.key.toLowerCase()) { e.preventDefault(); if (k.latch) { if (on) k.set(!k.down()); } else k.set(on); }
  }
  addEventListener("keydown", (e) => onKey(e, true));
  addEventListener("keyup", (e) => onKey(e, false));

  function tag(cfg) {                   // where an element's volts and amperes come from: the thing not to mistake
    const all = Object.keys(cfg.bind || {}).flatMap((slot) => wires(cfg, slot));
    const electric = all.filter((w) => /^(input|volts|amps|supply)/.test(w.to));
    return electric.length && mode === CIRCUIT ? "circuit" : "";      // live, all of them are ideal: the line at the top says so
  }
  const LATER = "Shown in Circuit";
  function missing(cfg) {               // why an element has nothing to show here, if so
    if (cfg.wrong) return cfg.wrong;
    const slots = desk.kinds[cfg.kind].bind;
    const need = Object.keys(slots).filter((n) => !slots[n].optional);
    if (!need.length) return "";
    const all = need.flatMap((n) => wires(cfg, n));
    if (!all.length) return "Joined to nothing yet: choose Arrange, then this element.";
    if (all.every((w) => w.is.wrong)) return all[0].is.wrong;
    if (mode === LIVE && all.every((w) => w.is.wrong || !w.is.live)) return LATER;
    return "";
  }
  async function build(cfg) {
    const k = desk.kinds[cfg.kind];
    if (k) await code(k.draws);
    const how = k && kinds[k.draws];
    const body = h("div", { class: "body" });
    const el = h("section", { class: "el" + (how?.bare ? " bare" : ""), "data-id": cfg.id, "data-kind": cfg.kind, "aria-label": cfg.title || k?.title },
      h("header", {}, h("h2", { text: cfg.title ?? "", title: cfg.title ?? "" }), h("span", { class: "tag", text: k ? tag(cfg) : "" })), body);
    const e = { cfg, el, body, view: null, later: false };
    const why = !k ? cfg.wrong || `no kind of element called ${cfg.kind}` : !how ? `elements/${k.draws}.js didn't load` : missing(cfg);
    e.later = why === LATER;
    if (k && cfg.kind !== "board") {                // pointing at an element marks its part on the board
      const to = Object.keys(cfg.bind || {}).flatMap((slot) => k.bind[slot]?.many ? [] : wires(cfg, slot).map((w) => w.to));
      for (const [ev, on] of [["pointerenter", true], ["pointerleave", false]]) el.addEventListener(ev, () => { for (const o of shown.values()) o.view?.mark?.(on ? to : []); });
    }
    try { if (how && !why) e.view = how.draw(body, e.me = handle(cfg)) || {}; } catch (err) { console.error(err); body.replaceChildren(h("div", { class: "nothing", text: `This element failed: ${err.message}` })); }
    if (why) body.append(h("div", { class: "nothing", text: why }));
    return e;
  }
  const place = (e) => narrow() ? e.cfg.phone : e.cfg.at;
  function put(e) {
    const home = e.cfg.dock ? $("shelf") : $("desk");
    if (e.el.parentNode !== home) home.append(e.el);
    if (e.cfg.dock) { e.el.style.gridArea = ""; e.el.hidden = !strip.open || tab() !== e.cfg.id; return; }
    const [x, y, w, hh] = place(e);
    e.el.hidden = e.later && !document.body.classList.contains("arranging");
    e.el.style.gridArea = `${y + 1 - (put.gone || []).filter((r) => r < y).length}/${x + 1}/span ${hh}/span ${w}`;
  }
  function putAll() {                   // what only Circuit knows isn't there in Live, and the rows it leaves empty close up
    const used = new Set(), left = new Set(), arranging = document.body.classList.contains("arranging");
    for (const e of shown.values()) { if (e.cfg.dock) continue; const [, y, , hh] = place(e); for (let r = y; r < y + hh; r++) (e.later && !arranging ? left : used).add(r); }
    put.gone = [...left].filter((r) => !used.has(r));
    paintStrip();
    for (const e of shown.values()) put(e);
  }

  // ---- the strip at the bottom: a tab for each element that is read at length, and what isn't simulated
  const LIMITS = " limits";
  function stored() { try { return JSON.parse(localStorage.getItem("boardman-bench-strip")) || {}; } catch { return {}; } }
  function store() { try { localStorage.setItem("boardman-bench-strip", JSON.stringify(strip)); } catch { /* a private window: it holds until the page is closed */ } }
  const limits = h("div", { class: "limits", tabindex: 0 });
  const tabs = () => [...(desk?.elements || []).filter((c) => c.dock && !shown.get(c.id)?.later).map((c) => [c.id, c.title || desk.kinds[c.kind]?.title || c.kind]), ...(limits.childElementCount ? [[LIMITS, `Not simulated (${limits.childElementCount})`]] : [])];
  function tab() { const all = tabs(); return all.some(([id]) => id === strip.tab) ? strip.tab : all[0]?.[0]; }
  function show(id, open = true) { strip.tab = id; strip.open = open; store(); putAll(); changed = true; Bench.arranging?.tab?.(id); }
  function paintStrip() {
    const now = tab(), all = tabs(), root = $("tabs"), had = root.contains(document.activeElement);
    $("dock").hidden = !all.length; $("dock").classList.toggle("folded", !strip.open);
    const low = $("desk").getBoundingClientRect().bottom + scrollY, bar = $("dockbar").offsetHeight;       // by itself it takes what the page leaves free
    $("dock").style.setProperty("--dock", `${strip.high || clamp(innerHeight - low - bar, 184, 300)}px`);
    $("fold").hidden = !strip.open;
    root.replaceChildren(...all.map(([id, title]) => h("button", { role: "tab", text: title, "aria-selected": String(strip.open && id === now), tabindex: id === now ? 0 : -1, onclick: () => show(id, !(strip.open && id === tab()) || document.body.classList.contains("arranging")) })));
    if (had) root.querySelector("[tabindex='0']")?.focus();
    if (limits.parentNode !== $("shelf")) $("shelf").append(limits);
    limits.hidden = !strip.open || now !== LIMITS;
  }
  $("tabs").addEventListener("keydown", (e) => {
    const all = tabs(), d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (d) { e.preventDefault(); show(all[(all.findIndex(([id]) => id === tab()) + d + all.length) % all.length][0], strip.open); }
  });
  $("fold").onclick = () => show(tab(), !strip.open);
  $("grip").addEventListener("pointerdown", (e) => {
    e.preventDefault(); $("grip").setPointerCapture(e.pointerId);
    const from = $("shelf").clientHeight, y = e.clientY, move = (ev) => { strip.high = clamp(from + y - ev.clientY, 80, innerHeight * .7); $("dock").style.setProperty("--dock", `${strip.high}px`); changed = true; };
    const up = () => { $("grip").removeEventListener("pointermove", move); store(); };
    $("grip").addEventListener("pointermove", move); $("grip").addEventListener("pointerup", up, { once: true }); $("grip").addEventListener("pointercancel", up, { once: true });
  });
  let loading = null;
  async function load(given) {
    if (loading) await loading;
    loading = (async () => {
      const d = given || await call("/api/desk");
      const before = desk;
      desk = d;
      const root = $("desk");
      root.style.setProperty("--columns", narrow() ? d.phone_columns : d.columns);
      const same = (a, b) => JSON.stringify([a.kind, a.title, a.bind, a.props, a.wrong]) === JSON.stringify([b.kind, b.title, b.bind, b.props, b.wrong]);
      const joinedSame = before && JSON.stringify(before.joined) === JSON.stringify(d.joined) && load.mode === mode;
      load.mode = mode;
      const keep = new Set(d.elements.map((e) => e.id));
      for (const [id, e] of shown) if (!keep.has(id)) { e.el.remove(); e.view?.gone?.(); shown.delete(id); }
      for (const cfg of d.elements) {
        let e = shown.get(cfg.id);
        if (!e || !same(e.cfg, cfg) || !joinedSame) {
          const fresh = await build(cfg);
          if (e) { e.view?.gone?.(); e.el.replaceWith(fresh.el); }
          shown.set(cfg.id, e = fresh);
          keys = keys.filter((x) => x.node.isConnected);
        }
        e.cfg = cfg;
      }
      putAll();
      changed = true;
      Bench.arranging?.loaded();
    })();
    try { await loading; } catch (e) { complain(e); } finally { loading = null; }
  }

  // ---- the run
  const seconds = (t) => t.toFixed(mode === CIRCUIT ? 4 : head.follow ? 1 : 2);
  // which engine the circuit runs on, and for the compiled one how far it is from ngspice: compared on random inputs
  function engine() {
    const e = run.engine;
    if (!e || e.engine === "exact") return e && e.why_exact.length ? "Firmware and circuit in ngspice: this one can't be compiled." : "Firmware and circuit in ngspice.";
    const off = e.error || {};
    return "Firmware and compiled circuit" + (off.volts != null ? `, at most ${figure(off.volts, "V")} and ${figure(off.amps, "A")} off ngspice in a trial.` : off.checking ? ", being compared with ngspice." : ", not compared with ngspice.");
  }
  function paintRun() {
    if (!desk) return;
    const c = mode === CIRCUIT;
    $("live").setAttribute("aria-pressed", !c); $("circuit").setAttribute("aria-pressed", c);
    $("run").textContent = run.running ? "Pause" : c ? "Run on" : "Run";
    $("run").disabled = $("step").disabled = ["starting", "compiling", "failed"].includes(run.state);
    $("step").textContent = c ? "Run 50 ms" : "Step 0.1 s";
    $("speed").hidden = c; $("replay").hidden = head.follow && !(c && lastT > 0);
    const pace = run.pace;
    $("run").classList.toggle("main", !run.running); document.body.classList.toggle("running", !!run.running);
    $("how").textContent = !c ? `${plan.mcu_part} · firmware only, ideal inputs`
      : run.state === "starting" ? "Starting the circuit and the firmware…"
      : run.state === "failed" ? "The circuit can't run; why stands above. Live still works."
      : run.state === "compiling" ? "Compiling the circuit: the first time this takes a moment…"
      : engine() + (pace ? ` 1 s takes ${pace >= 90 ? Math.round(pace / 60) + " min" : (pace < 10 ? pace.toFixed(1) : Math.round(pace)) + " s"}.` : " Press Run on, then work the inputs.");
    $("engine").hidden = !c || !run.engine || run.engine.why_exact.length > 0;
    $("engine").textContent = run.engine && run.engine.engine === "exact" ? "Use the fast circuit" : "Use ngspice itself";
    $("clock").classList.toggle("past", !head.follow);
    $("clock").textContent = !head.follow ? `Looking back at ${seconds(head.t)} s`
      : `${seconds(lastT)} s` + (!c && run.running && pace ? (pace > 1.15 ? ` · ${(1 / pace).toFixed(2)}× real time` : " · real time") : "");
    $("when").max = end() || 1; if (document.activeElement !== $("when") || head.playing) $("when").value = moment();
    $("play").textContent = head.playing ? "Stop" : "Replay";
    $("now").hidden = head.follow;
    const said = JSON.stringify([plan.not_simulated, run.noticed, desk.wrong_kinds]);
    if (limits.dataset.said !== said) {
      limits.dataset.said = said;
      limits.replaceChildren(...[...new Set([...(run.noticed || []), ...plan.not_simulated, ...desk.wrong_kinds])].map((t) => h("p", { text: t })));
      paintStrip();
    }
  }
  function latest() { head.follow = true; head.playing = false; changed = true; }
  function frame(now) {
    const dt = Math.min(now - (frame.was || now), 200) / 1000;
    frame.was = now;
    if (head.playing) {
      head.t += dt * +$("slow").value;
      if (head.t >= head.end) { head.t = head.end; head.playing = false; }
      changed = true;
      paintRun();
    }
    if (changed) {
      changed = false;
      for (const e of shown.values()) if (e.view?.show && !e.el.hidden) { try { e.view.show(); } catch (err) { console.error(e.cfg.id, err); e.view.show = null; } }
    }
    requestAnimationFrame(frame);
  }

  $("live").onclick = () => act({ do: "mode", mode: LIVE }).then(() => load());
  $("circuit").onclick = () => act({ do: "mode", mode: CIRCUIT }).then(() => load());
  $("run").onclick = () => { latest(); act({ do: run.running ? "pause" : "run" }); };
  $("step").onclick = () => { latest(); act({ do: "step", seconds: mode === CIRCUIT ? 0.05 : 0.1 }); };
  $("restart").onclick = async (e) => {       // a new simulator takes a few seconds to start
    latest(); e.target.disabled = true; e.target.textContent = "Restarting…";
    await act({ do: "restart" });
    e.target.disabled = false; e.target.textContent = "Restart";
  };
  $("speed").onchange = (e) => act({ do: "speed", value: +e.target.value });
  $("play").onclick = () => {
    if (head.playing) { head.playing = false; paintRun(); return; }
    if (head.follow) { head.end = lastT; head.t = 0; } else if (head.t >= head.end - 1e-9) head.t = 0;
    head.follow = false; head.playing = true;
  };
  $("when").oninput = (e) => look(+e.target.value);
  $("now").onclick = latest;
  $("engine").onclick = () => act({ do: "mode", mode: run.engine.engine === "exact" ? CIRCUIT : "exact" });
  $("inside").onclick = () => open("/inside", "boardman-inside", "width=1360,height=860");
  let wide = !narrow();
  addEventListener("resize", () => {
    changed = true; if (desk) paintStrip();
    if (wide === !narrow()) return;
    wide = !narrow();
    $("desk").style.setProperty("--columns", narrow() ? desk.phone_columns : desk.columns);
    putAll();
  });

  async function start() {
    plan = await call("/api/plan");
    $("title").textContent = document.title = plan.board;
    if (!("open" in stored())) strip.open = innerHeight > 620 && !narrow();
    await load();
    poll();
    requestAnimationFrame(frame);
  }
  const api = { element, h, s, clamp, figure, last, least, turn, arc, call, complain, load, send, shown, narrow, put, putAll, showTab: show, touch: () => { changed = true; }, get desk() { return desk; }, get plan() { return plan; }, get mode() { return mode; }, arranging: null };
  addEventListener("DOMContentLoaded", () => start().catch(complain));
  return api;
})();
