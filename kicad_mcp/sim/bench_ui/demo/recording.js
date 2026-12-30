"use strict";
/* The recorded runs of a board (kicad_mcp/sim/demo.py), played back as if the board were there: give() it an input, read() what an address
   has at this moment, and fetch() what the inside view asks the bench's server. Nothing is worked out here: a control stands at rest or at a
   recorded place, and what follows is the run that was recorded for it. No drawing and no page: it can be tried without a browser. */
class Recording {
  static MOST_STORIES = 40;

  // the text in the page: base64 of gzip of {pieces, whole}, where {"$": n} stands for a piece, which itself may use the earlier ones
  static async unpacked(text) {
    const bytes = Uint8Array.from(atob(text.trim()), (c) => c.charCodeAt(0));
    return Recording.joined(JSON.parse(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).text()));
  }
  static joined({ pieces, whole }) {
    const done = [];
    const open = (v) => {
      if (v === null || typeof v !== "object") return v;
      if (Array.isArray(v)) return v.map(open);
      const names = Object.keys(v);
      return names.length === 1 && names[0] === "$" ? done[v.$] : Object.fromEntries(names.map((k) => [k, open(v[k])]));
    };
    for (const p of pieces) done.push(open(p));
    return open(whole);
  }

  #waiting = []; #run = null; #hand = null; #values; #stories = []; #count = 0; #id = 0; #urls = new Map();

  constructor(told, clock = () => performance.now() / 1000) {
    this.told = told; this.clock = clock; this.began = clock();
    this.#values = { ...told.rest.values };
    this.controls = told.controls.map((c) => ({ ...c, places: [], place: null, asked: [...c.rest] }));
    // the runs come in pairs: from rest to a place, and back from there
    for (let i = 0; i + 1 < told.runs.length; i += 2) {
      const there = told.runs[i], c = this.control(Object.keys(there.give)[0]);
      c.places.push({ at: c.addresses.map((a) => there.give[a]), there, back: told.runs[i + 1] });
    }
    this.#count = told.rest.look.count; this.#id = Math.max(this.#count, ...told.rest.look.stories.map((s) => s.id));
    this.starts = 1;
  }
  control(address) { return this.controls.find((c) => c.addresses.includes(address)); }

  // ---- the board's side
  /* Put an input, or both of a stick, somewhere. A control goes to its nearest recorded place; as each was recorded alone, one that was worked
     before is let go first. For a control with one place, true and false are that place and rest, whatever its values are. */
  give(values) {
    const c = this.control(Object.keys(values)[0]);
    if (!c) throw new Error("This was not recorded.");
    c.addresses.forEach((a, i) => { if (a in values) c.asked[i] = typeof values[a] === "boolean" && c.places.length === 1 ? (values[a] ? c.places[0].at : c.rest)[i] : values[a]; });
    const place = this.#nearest(c, c.asked);
    if (this.#hand && this.#hand !== c && this.#hand.place) this.#go(this.#hand, null);
    this.#hand = c;
    this.#go(c, place);
  }
  #nearest(c, at) {
    if (at.every((v) => typeof v === "number")) {
      const far = (p) => p.reduce((sum, v, i) => sum + (v - at[i]) ** 2, 0);
      return c.places.reduce((best, p) => far(p.at) < far(best ? best.at : c.rest) ? p : best, null);
    }
    const found = [null, ...c.places].find((p) => (p ? p.at : c.rest).every((v, i) => v === at[i]));
    if (found === undefined) throw new Error("This value was not recorded.");
    return found;
  }
  #go(c, place) {
    if (place === c.place) return;
    if (place && c.place && this.#waiting.at(-1)?.c === c && this.#waiting.at(-1).place) this.#waiting.pop();      // of a stick on its way only the newest place waits
    this.#waiting.push({ c, place, run: place ? place.there : c.place.back, held: !!(place && c.place) });
    c.place = place;
  }
  read(address) { return this.#values[address]; }
  get values() { return { ...this.#values }; }
  /* Let the time go on. True: something changed. The runs go at the board's own speed, one after another. */
  tick() {
    const now = this.clock();
    let changed = false;
    while (this.#run || this.#waiting.length) {
      const r = this.#run ||= this.#start(this.#waiting.shift(), now);
      while (r.i < r.run.samples.length && r.run.samples[r.i][0] <= now - r.from) { Object.assign(this.#values, r.run.samples[r.i++][1]); changed = true; }
      if (r.i < r.run.samples.length) break;
      this.#values = Object.assign({}, this.told.rest.values, ...r.run.samples.map(([, v]) => v), r.run.give);     // of what an earlier run left, nothing stays
      this.#run = null; changed = true;
    }
    return changed;
  }
  #start(next, now) {
    const s = next.run.story, last = this.#stories.at(-1);
    if (s) {
      const on = next.held && last?.c === next.c;            // still the same turn of the stick: the same story, at another place
      const shift = this.t(now) - s.t, story = { ...s, id: on ? last.story.id : ++this.#id, t: s.t + shift, steps: s.steps.map((x) => ({ ...x, t: x.t + shift, end: x.end + shift })) };
      if (on) this.#stories.pop();
      this.#stories.push({ c: next.c, story, changed: ++this.#count });
      if (this.#stories.length > Recording.MOST_STORIES) this.#stories.shift();
    }
    return { ...next, from: now, i: 0 };
  }

  // ---- the inside view's side: what the bench's server would answer
  t(now = this.clock()) { return this.told.rest.look.t + now - this.began; }
  look(after, starts) {
    const { stories, ...rest } = this.told.rest.look, all = starts !== this.starts;
    return { ...rest, starts: this.starts, count: this.#count, t: this.t(), panes: this.told.panes, stories: [...(all ? stories : []), ...this.#stories.filter((s) => all || s.changed > after).map((s) => s.story)] };
  }
  #file(path) {
    if (path === "/board.svg") return this.told.board;
    const at = path.match(/^\/api\/inside\/([^/]+\/.+)$/);
    return at ? this.told.files[decodeURIComponent(at[1])] : undefined;
  }
  /* An address for a file of the recording, which an image can have too. */
  url(path) {
    const text = this.#file(path);
    if (text == null) return path;
    if (!this.#urls.has(path)) this.#urls.set(path, URL.createObjectURL(new Blob([text], { type: /^\s*<(\?xml|svg)/.test(text) ? "image/svg+xml" : "text/plain" })));
    return this.#urls.get(path);
  }
  async fetch(path) {
    for (const [own, url] of this.#urls) if (url === path) path = own;
    const [name, query] = path.split("?"), asks = new URLSearchParams(query), file = this.#file(name);
    if (file != null) return new Response(file);
    const pane = name.match(/^\/api\/inside\/([^/]+)$/), found = pane ? this.told.grounds[pane[1]]
      : name !== "/api/inside" ? null : asks.has("story") ? this.told.rest.look.stories.find((s) => s.id === +asks.get("story")) : this.look(+asks.get("after"), +asks.get("starts"));
    return found ? Response.json(found) : Response.json({ error: "This was not recorded." }, { status: 404 });
  }
}
globalThis.Recording = Recording;
