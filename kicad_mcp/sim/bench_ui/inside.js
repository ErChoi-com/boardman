/* The inside view's page. It asks what happened since, lets one story be gone through step by step, and tells every pane which
   moment is on show; what a pane makes of it is in panes/<name>.js, a class with show(moment). It knows no pane by name. */
const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg", POLL_MS = 250, HERE = { net: "Circuit", part: "Circuit", amps: "Circuit", pin: "Chip", block: "Chip", interrupt: "Chip", out: "Outside" };

export function h(tag, attrs, ...children) {
  const e = tag.startsWith("svg:") ? document.createElementNS(SVG, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "text") e.textContent = plain(v); else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null) e.append(c);
  return e;
}
export const plain = (text) => String(text).replaceAll("{slash}", "/");       // KiCad writes a / inside a net's name so
export const span = (s) => s == null ? "" : Math.abs(s) >= 1 ? `${+s.toFixed(2)} s` : Math.abs(s) >= 1e-4 ? `${+(s * 1e3).toFixed(2)} ms` : `${+(s * 1e6).toFixed(1)} µs`;
export const often = (n) => n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M/s` : n >= 1e3 ? `${+(n / 1e3).toFixed(n < 1e4 ? 1 : 0)}k/s` : `${+n.toFixed(n < 10 ? 1 : 0)}/s`;
const place = (st) => st.code ? "Firmware" : HERE[st.lit[0].split(":")[0]] || "Outside";

// who answers: the bench's server, or a recording of a board that the page has brought along (demo/recording.js)
const source = globalThis.Recorded || { fetch: (path) => fetch(path), url: (path) => path };
const stories = new Map(), panes = [];
let after = 0, starts = 0, last = {}, story = null, at = 0, playing = true, turned = 0, painted = null, idle = 0, wide = matchMedia("(min-width:900px)");

async function get(path) {
  const r = await source.fetch(path);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r;
}
const json = async (path) => (await get(path)).json();

// ---- what is on show
function moment() {
  const steps = story ? story.steps || [] : [], state = { ...(story ? story.before : last.now) };
  for (const st of steps.slice(0, at + 1)) Object.assign(state, st.set);
  return { story, steps, at, step: steps[at] || null, state, often: last.often || {}, ideal: last.ideal };
}
function show() {
  const m = moment(), key = [story && story.id, at, m.steps.length].join();
  if (key === painted && story || !story && performance.now() - idle < 1000) return;
  idle = performance.now();
  const other = !painted || painted.split(",")[0] !== key.split(",")[0];
  painted = key;
  for (const p of panes) p.draw.show(m);
  $("count").textContent = m.step ? `${at + 1} of ${m.steps.length}` : "";
  $("say").textContent = m.step ? said(m.step) : "";
  const from = m.step && m.step.after != null ? m.steps[m.step.after] : null;
  $("why").textContent = !story ? "Press or change something on the board: what it sets off shows here, step by step." : from ? `${m.step.how === "by" ? "because" : "right after"} ${said(from)}` : story.given ? "" : `comes again every ${span(story.every)}`;
  $("play").textContent = playing ? "Pause" : at >= m.steps.length - 1 && story ? "Again" : "Play";
  $("back").disabled = !story || !at; $("on").disabled = !story || at >= m.steps.length - 1;
  paintSteps(m, other);
  paintStories();
  if (!wide.matches && m.step) open_(panes.find((p) => p.title === place(m.step)) || panes.find((p) => p.draw.has && p.draw.has(m.step)));
}
const said = (st) => (st.code ? `${st.code.chain[0][0]}() ` : "") + plain(st.say);

function paintSteps(m, other) {
  const box = $("steps");
  if (other) box.replaceChildren();
  m.steps.forEach((st, i) => {
    let li = box.children[i];
    if (!li) box.append(li = h("li", {}, h("button", { onclick: () => { playing = false; go(i); } }, h("span", { class: "when" }), h("span", { class: "place" }), h("span", { class: "what" }))));
    const [when, where, what] = li.firstChild.children;
    when.textContent = i ? `+${span(st.t - m.steps[0].t)}` : "start";
    where.textContent = st.code ? st.code.chain[0][0] : place(st);
    what.textContent = plain(st.say);
    li.className = i === at ? "here" : i < at ? "done" : "";
    li.firstChild.setAttribute("aria-current", i === at ? "step" : "false");
  });
  while (box.children.length > m.steps.length) box.lastChild.remove();
  const li = box.children[at];
  if (li) box.scrollTo({ left: li.offsetLeft - box.clientWidth / 2 + li.offsetWidth / 2, behavior: other ? "auto" : "smooth" });
}
function paintStories() {
  const all = [...stories.values()], mine = all.filter((s) => s.given).reverse(), own = all.filter((s) => !s.given && s.times > 2).sort((a, b) => (a.every || 9) - (b.every || 9));
  const row = (s) => h("button", { class: story && s.id === story.id ? "here" : null, onclick: () => choose(s) }, h("span", { text: (s.in ? `${s.in}() ` : "") + s.say }), h("small", { text: s.given ? `at ${span(s.t)}` : `every ${span(s.every)}` }));
  const key = JSON.stringify([mine.map((s) => s.id), own.map((s) => s.kind), story && story.id]);
  if ($("stories").dataset.key === key) return;
  $("stories").dataset.key = key;
  $("stories").replaceChildren(h("h2", { text: "What you did" }), ...(mine.length ? mine.map(row) : [h("p", { text: "Nothing yet." })]), ...(own.length ? [h("h2", { text: "Goes on by itself" }), ...own.map(row)] : []));
}
async function choose(s) {
  if (!s.given) {
    try { s = { ...await json(`/api/inside?story=${s.id}`) }; } catch (e) { return complain(e); }
  }
  story = s; at = 0; playing = true; turned = performance.now(); show();
}
function go(i) {
  if (!story) return;
  at = Math.min(Math.max(i, 0), story.steps.length - 1); turned = performance.now(); show();
}
function tick() {
  if (playing && story && performance.now() - turned > +$("pace").value) {
    if (at < story.steps.length - 1) go(at + 1);
    else if (performance.now() - turned > 2500) { playing = false; painted = null; show(); }
  }
  requestAnimationFrame(tick);
}

// ---- the panes
function open_(p) {
  if (!p) return;
  for (const q of panes) { q.el.classList.toggle("on", q === p); q.tab.setAttribute("aria-selected", q === p); }
}
async function build(list) {
  for (const p of list) {
    const el = h("section", { class: `pane ${p.name}`, "aria-label": p.title }), body = h("div", { class: "body" }), side = h("span", { class: "side" });
    el.append(h("header", {}, h("h2", { text: p.title }), side), body);
    $("panes").append(el);
    const [Draw, ground] = [(await import(`/panes/${p.name}.js`)).default, await json(`/api/inside/${p.name}`)];
    const pane = { ...p, el, tab: h("button", { role: "tab", text: p.title, onclick: () => open_(pane) }) };
    pane.draw = new Draw({ body, side, file: (name) => source.url(`/api/inside/${p.name}/${encodeURIComponent(name)}`), get }, ground);
    $("tabs").append(pane.tab);
    panes.push(pane);
  }
  open_(panes[0]);
}

// ---- what comes in
// how far the compiled circuit was from ngspice, as far as that is known
const off = (e) => !e || e.engine !== "live" ? " in ngspice" : e.error && e.error.volts != null ? `, compiled: at most ${+(e.error.volts * 1e3).toPrecision(2)} mV off ngspice in a trial` : ", compiled";
let trouble = "";
function complain(e) { trouble = e ? e.message || String(e) : ""; $("trouble").textContent = trouble; }
async function poll() {
  try {
    const got = await json(`/api/inside?after=${after}&starts=${starts}`);
    if (got.wait) { complain(got.wait); return setTimeout(poll, 600); }
    if (got.starts !== starts) {                // another run: nothing of the old one holds
      starts = got.starts; stories.clear(); story = null; painted = null;
      panes.splice(0); idle = 0; $("panes").replaceChildren(); $("tabs").replaceChildren();
      await build(got.panes);
      const lacks = $("limits");
      lacks.hidden = !got.cannot.length; lacks.firstElementChild.textContent = `What this view can't show (${got.cannot.length})`;
      lacks.lastElementChild.replaceChildren(...got.cannot.map((c) => h("li", { text: c })));
    }
    $("how").textContent = got.ideal ? "Ideal levels: the live run has no circuit" : `Voltages from the simulated circuit${off(got.now["circuit:engine"])}`;
    after = got.count; last = got;
    let fresh = null;
    for (const s of got.stories) {
      for (const [id, old] of stories) if (!s.given && old.kind === s.kind) stories.delete(id);
      if (s.given && !stories.has(s.id)) fresh = s;
      stories.set(s.id, s);
      if (story && story.id === s.id) story = s;
    }
    if (trouble) complain(null);
    if (fresh && (!story || !playing || at >= story.steps.length - 1 || story.given && fresh.at !== story.at)) { story = fresh; at = 0; playing = true; turned = performance.now(); }
    show(); paintStories();
  } catch (e) { complain(e); }
  setTimeout(poll, POLL_MS);
}

$("play").onclick = () => { if (!story) return; if (!playing && at >= story.steps.length - 1) at = 0; playing = !playing; turned = performance.now(); painted = null; show(); };
$("back").onclick = () => { playing = false; go(at - 1); };
$("on").onclick = () => { playing = false; go(at + 1); };
addEventListener("keydown", (e) => {
  if (e.defaultPrevented || e.target.closest("select,input")) return;
  if (e.key === "ArrowRight") $("on").click(); else if (e.key === "ArrowLeft") $("back").click(); else if (e.key === " " && e.target === document.body) $("play").click(); else return;
  e.preventDefault();
});
poll(); tick();
