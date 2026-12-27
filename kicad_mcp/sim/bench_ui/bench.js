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
  const head = { follow: true, playing: false, t: 0 };         // the moment on show, when it isn't the latest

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
    const text = Number.isInteger(n) ? String(n) : n.toFixed(b >= 1000 ? 0 : b >= 100 ? 1 : b >= 10 ? 2 : 3).replace(/\.?0+$/, "");
    return text + (u ? (u === "%" || u.startsWith("°") ? "" : " ") + u : "");
  }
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
    if (j.error) throw new Error(j.error);
    return j;
  }
  let trouble = "", troubleAt = 0;
  function complain(e) { trouble = e && e.message || String(e); troubleAt = Date.now(); paintTrouble(); }
  function paintTrouble() {
    const all = [...(Date.now() - troubleAt < 8000 && trouble ? [trouble] : []), ...(run.error ? [run.error] : []), ...(run.errors || [])];
    const text = all.join("\n");
    if ($("trouble").textContent !== text) $("trouble").textContent = text;
  }
  // inputs go one after another; of a dragged one only its newest value waits, a press and its release both arrive
  let waiting = [], sending = false;
  function send(to, value) {
    const i = waiting.findIndex((w) => w.to === to);
    if (i >= 0 && typeof value !== "boolean" && typeof waiting[i].value === "number" && typeof value === "number" && !to.startsWith("turn:")) waiting[i].value = value;
    else waiting.push({ to, value });
    if (!head.follow) latest();
    pump();
  }
  async function pump() {
    if (sending) return;
    sending = true;
    while (waiting.length) {
      const values = {};
      while (waiting.length && !(waiting[0].to in values)) { const w = waiting.shift(); values[w.to] = w.value; }
      const since = performance.now();
      try { await call("/api/act", { do: "give", values }); } catch (e) { complain(e); }
      await new Promise((r) => setTimeout(r, Math.max(0, SEND_MS - (performance.now() - since))));
    }
    sending = false;
  }
  const act = (body) => call("/api/act", body).catch(complain);

  // ---- what happened, and when
  function note(to, t, v) {
    let q = series.get(to);
    if (!q) series.set(to, q = { t: [], v: [] });
    q.t.push(t); q.v.push(v);
  }
  function forget() { series.clear(); head.follow = true; head.playing = false; for (const e of shown.values()) e.view?.clear?.(); }
  function index(q, t) {                // of the last change at or before t
    let a = 0, b = q.t.length;
    while (a < b) { const m = (a + b) >> 1; if (q.t[m] <= t + 1e-12) a = m + 1; else b = m; }
    return a - 1;
  }
  const moment = () => head.follow ? lastT : head.t;
  function read(to) {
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
    if (r.samples.length) changed = true;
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
      send, read, last: (to) => last(read(to)), series: (to) => series.get(to), index, now: moment, mode: () => mode, running: () => run.running,
      // a slot's range and unit: what is set on the element, else what the signal says
      range: (slot = "value") => {
        const is = wires(cfg, slot)[0]?.is || {};
        return { min: props.min ?? is.min ?? 0, max: props.max ?? is.max ?? 100, unit: props.unit ?? is.unit ?? "" };
      },
      // presses that work with mouse, touch and keyboard, several at a time
      press(node, to, { latch = false, key = "" } = {}) {
        let down = false;
        const set = (on) => { if (on === down) return; down = on; node.classList.toggle("down", on); node.setAttribute("aria-pressed", on); send(to, on); };
        node.classList.add("press"); node.setAttribute("role", "button"); node.setAttribute("tabindex", "0");
        node.addEventListener("pointerdown", (e) => {
          if (e.button) return;
          e.preventDefault(); node.classList.add("by-hand"); node.focus({ preventScroll: true });
          if (latch || e.shiftKey || node.dataset.held) { const on = !down; set(on); node.dataset.held = on && !latch ? "1" : ""; if (!node.dataset.held) delete node.dataset.held; return; }
          node.setPointerCapture(e.pointerId); set(true);
          const up = () => { node.removeEventListener("pointerup", up); node.removeEventListener("pointercancel", up); set(false); };
          node.addEventListener("pointerup", up); node.addEventListener("pointercancel", up);
        });
        const mine = (e) => e.key === " " || e.key === "Enter";
        node.addEventListener("keydown", (e) => { node.classList.remove("by-hand"); if (mine(e) && !e.repeat) { e.preventDefault(); latch ? set(!down) : set(true); } });
        node.addEventListener("keyup", (e) => { if (mine(e) && !latch) set(false); });
        node.addEventListener("blur", () => { if (!latch && !node.dataset.held) set(false); });
        if (key) keys.push({ key: key.toLowerCase(), node, set, latch, down: () => down });
        return { show: (on) => { if (document.activeElement !== node || !down) { down = !!on; node.classList.toggle("down", down); node.setAttribute("aria-pressed", down); } } };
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
    return electric.length ? (mode === CIRCUIT ? "circuit" : electric.some((w) => w.is.live) ? "ideal input" : "") : "";
  }
  function missing(cfg) {               // why an element has nothing to show here, if so
    if (cfg.wrong) return cfg.wrong;
    const slots = desk.kinds[cfg.kind].bind;
    const need = Object.keys(slots).filter((n) => !slots[n].optional);
    if (!need.length) return "";
    const all = need.flatMap((n) => wires(cfg, n));
    if (!all.length) return "Joined to nothing yet: choose Arrange, then this element.";
    if (all.every((w) => w.is.wrong)) return all[0].is.wrong;
    if (mode === LIVE && all.every((w) => w.is.wrong || !w.is.live)) return "Known only in Circuit";
    return "";
  }
  async function build(cfg) {
    const k = desk.kinds[cfg.kind];
    if (k) await code(k.draws);
    const how = k && kinds[k.draws];
    const body = h("div", { class: "body" });
    const el = h("section", { class: "el" + (how?.bare ? " bare" : ""), "data-id": cfg.id, "data-kind": cfg.kind, "aria-label": cfg.title || k?.title },
      h("header", {}, h("h2", { text: cfg.title ?? "", title: cfg.title ?? "" }), h("span", { class: "tag", text: k ? tag(cfg) : "" })), body);
    const e = { cfg, el, body, view: null };
    const why = !k ? cfg.wrong || `no kind of element called ${cfg.kind}` : !how ? `elements/${k.draws}.js didn't load` : missing(cfg);
    try { if (how && !why) e.view = how.draw(body, e.me = handle(cfg)) || {}; } catch (err) { console.error(err); body.replaceChildren(h("div", { class: "nothing", text: `This element failed: ${err.message}` })); }
    if (why) body.append(h("div", { class: "nothing", text: why }));
    return e;
  }
  function put(e) {
    const [x, y, w, hh] = narrow() ? e.cfg.phone : e.cfg.at;
    e.el.style.gridArea = `${y + 1}/${x + 1}/span ${hh}/span ${w}`;
  }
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
          if (e) { e.view?.gone?.(); e.el.replaceWith(fresh.el); } else root.append(fresh.el);
          shown.set(cfg.id, e = fresh);
          keys = keys.filter((x) => x.node.isConnected);
        }
        e.cfg = cfg; put(e);
      }
      changed = true;
      Bench.arranging?.loaded();
    })();
    try { await loading; } catch (e) { complain(e); } finally { loading = null; }
  }

  // ---- the run
  const seconds = (t) => t >= 100 ? t.toFixed(1) : t.toFixed(3);
  function paintRun() {
    if (!desk) return;
    const c = mode === CIRCUIT;
    $("live").setAttribute("aria-pressed", !c); $("circuit").setAttribute("aria-pressed", c);
    $("run").textContent = run.running ? "Pause" : c ? "Run on" : "Run";
    $("run").disabled = $("step").disabled = run.state === "starting" || run.state === "failed";
    $("step").textContent = c ? "Run 50 ms" : "Step 0.1 s";
    $("speedbox").hidden = c; $("replay").hidden = !c || lastT <= 0;
    const pace = run.pace;
    $("what").textContent = !c ? "Firmware live, on ideal inputs. The circuit isn't simulated here."
      : run.state === "starting" ? "Starting the circuit and the firmware…"
      : "Firmware and circuit together" + (pace ? `: one second of the board takes ${pace >= 90 ? Math.round(pace / 60) + " min" : Math.round(pace) + " s"} here.` : ". Press Run 50 ms, then work the inputs.");
    $("clock").textContent = c && !head.follow ? `showing ${seconds(head.t)} s of ${seconds(lastT)} s`
      : `${seconds(lastT)} s` + (!c && run.running && pace ? (pace > 1.15 ? ` · ${(1 / pace).toFixed(2)}× real time` : " · real time") : "");
    if (head.follow || head.playing) { $("when").max = lastT || 1; $("when").value = moment(); }
    $("play").textContent = head.playing ? "Stop" : "Replay";
    $("now").disabled = head.follow;
    const said = JSON.stringify([plan.not_simulated, run.noticed, desk.wrong_kinds]);
    if ($("notes").dataset.said !== said) {
      $("notes").dataset.said = said;
      const all = [...new Set([...(run.noticed || []), ...plan.not_simulated, ...desk.wrong_kinds])];
      $("notes").replaceChildren(...(all.length ? [h("details", {}, h("summary", { text: `What isn't simulated (${all.length})` }), all.map((t) => h("p", { text: t })))] : []));
    }
  }
  function latest() { head.follow = true; head.playing = false; changed = true; }
  function frame(now) {
    const dt = Math.min(now - (frame.was || now), 200) / 1000;
    frame.was = now;
    if (head.playing) {
      head.t += dt * +$("slow").value;
      if (head.t >= lastT) { head.t = lastT; head.playing = false; }
      changed = true;
      paintRun();
    }
    if (changed) {
      changed = false;
      for (const e of shown.values()) if (e.view?.show) { try { e.view.show(); } catch (err) { console.error(e.cfg.id, err); e.view.show = null; } }
    }
    requestAnimationFrame(frame);
  }

  $("live").onclick = () => act({ do: "mode", mode: LIVE }).then(() => load());
  $("circuit").onclick = () => act({ do: "mode", mode: CIRCUIT }).then(() => load());
  $("run").onclick = () => { latest(); act({ do: run.running ? "pause" : "run" }); };
  $("step").onclick = () => { latest(); act({ do: "step", seconds: mode === CIRCUIT ? 0.05 : 0.1 }); };
  $("restart").onclick = () => { latest(); act({ do: "restart" }); };
  $("speed").onchange = (e) => act({ do: "speed", value: +e.target.value });
  $("play").onclick = () => {
    if (head.playing) { head.playing = false; paintRun(); return; }
    if (head.follow || head.t >= lastT - 1e-9) head.t = 0;
    head.follow = false; head.playing = true;
  };
  $("when").oninput = (e) => { head.follow = false; head.playing = false; head.t = +e.target.value; changed = true; paintRun(); };
  $("now").onclick = latest;
  let wide = !narrow();
  addEventListener("resize", () => {
    changed = true;
    if (wide === !narrow()) return;
    wide = !narrow();
    $("desk").style.setProperty("--columns", narrow() ? desk.phone_columns : desk.columns);
    for (const e of shown.values()) put(e);
  });

  async function start() {
    plan = await call("/api/plan");
    $("title").textContent = document.title = plan.board;
    $("mcu").textContent = `${plan.mcu_part} · ${plan.mcu}`;
    await load();
    poll();
    requestAnimationFrame(frame);
  }
  const api = { element, h, s, clamp, figure, last, turn, arc, call, complain, load, send, shown, narrow, put, touch: () => { changed = true; }, get desk() { return desk; }, get plan() { return plan; }, get mode() { return mode; }, arranging: null };
  addEventListener("DOMContentLoaded", () => start().catch(complain));
  return api;
})();
