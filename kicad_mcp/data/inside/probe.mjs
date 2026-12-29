// The same as Probe.cs for the simulators in JavaScript: tells what the firmware does with the chip and its memory, from outside of the
// simulator. What is told, and how much of it, is written down in sim/inside/sources/probe.py. Nothing here knows a chip: each has a
// module beside this one that says what blocks there are and tells of every access.
const READ = 0, WRITE = 1, USE = 2, STORE = 3, BEGIN = 4, LINE = 5;
const MOST_EVENTS = 20000;                      // between two drains
const MOST_CALLERS = 24, NONE = 2 ** 40, LATELY_S = 0.05;

const CHIPS = { atmega328p: './avr.mjs', attiny85: './avr.mjs', rp2040: './rp2040.mjs' };
let probe = null;

export async function answer(chip, m) {
  if (m.do === 'describe') {
    probe?.close();
    probe = new Probe(new (await import(CHIPS[chip.cfg.chip])).Inside(chip));
    return probe.on.describe();
  }
  if (m.do === 'open') { probe.open(m); return {}; }
  if (m.do === 'drain') return probe.drain();
  probe?.close();
  return {};
}

// how often something came lately
class Pace {
  constructor() { this.since = -Infinity; this.changes = 0; this.restless = false; }

  // once more: whether it is one of few. What came often in the last window is told of again after a calm one
  rests(t, window, most) {
    if (t - this.since > window) { this.restless = this.changes > most && t - this.since < 2 * window; this.since = t; this.changes = 0; }
    return ++this.changes <= most && !this.restless;
  }
}

// an instruction, or what one instruction does with one address
class Seen {
  constructor(value) { this.value = value; this.count = 0; this.changes = new Pace(); this.news = new Pace(); this.values = new Map(); }

  // whether it had this value a moment ago: one that goes through the inputs of a converter in turn always reads another
  had(value, t) {
    const at = this.values.get(value);
    this.values.delete(value);
    this.values.set(value, t);
    if (this.values.size > 8) this.values.delete(this.values.keys().next().value);
    return t - at < LATELY_S;
  }
}

class Probe {
  constructor(on) { this.on = on; }

  open(how) {
    this.close();
    Object.assign(this, how, { aside: new Set(how.aside), reads: new Map(), writes: new Map(), codes: new Map(), fresh: new Map(), handled: new Map(),
                               events: [], paths: new Map(), told: new Set(), active: [], lost: 0, lines: new Map() });
    this.on.start(this);
    this.running = true;
  }

  close() {
    if (this.running) this.on.stop();
    this.running = false;
  }

  drain() {
    const used = [], paths = {}, count = x => { const n = x.count; x.count = 0; return n; };
    for (const way of [this.reads, this.writes]) for (const x of way.values()) if (x.block && x.count) used.push([x.pc, x.at, count(x)]);
    for (const [key, id] of this.paths) if (!this.told.has(id)) { paths[id] = key ? key.split(',').map(Number) : []; this.told.add(id); }
    const out = { lost: this.lost, events: this.events, used, irqs: Object.fromEntries(this.handled), paths };
    this.events = []; this.handled = new Map(); this.lost = 0;
    return out;
  }

  // ---- what the chip's module tells of
  // an access of the firmware: to a block's register, or (block false) to memory
  access(writes, pc, at, width, value, block) {
    const moved = this.moved;
    this.moved = false;
    if (writes) {
      if (!block && this.aside.has(pc)) this.fresh.delete(at);
      else this.site(this.writes, block ? WRITE : STORE, pc, at, width, value, block, moved);
    } else if (block) this.site(this.reads, READ, pc, at, width, value, block);
    else {
      const f = this.fresh.get(at);
      if (f && !f.users.has(pc)) { f.users.add(pc); this.tell(USE, pc, at, width, value, f.was); }
    }
  }

  begin(number) {
    this.active.push(number);
    const n = (this.handled.get(number) ?? 0) + 1;
    this.handled.set(number, n);
    if (n <= this.most) this.tell(BEGIN, 0, number, 0, 0, null);
  }

  end() { this.active.pop(); }

  // a pin of a port whose address is `at`; level null: nobody drives it
  line(at, number, level) {
    const key = `${at} ${number}`, was = this.lines.get(key);
    if (was?.value === level) return;
    const p = was ?? new Seen(level);
    this.lines.set(key, p);
    p.value = level;
    if (!was || !p.changes.rests(this.on.now(), this.window, this.most)) return;
    this.moved = true;                          // the write that is told of next did it, even one of the same value
    this.tell(LINE, 0, at, number, level, 1 - level);
  }

  // ---- what is worth telling
  code(pc) {
    let c = this.codes.get(pc);
    if (!c) this.codes.set(pc, c = new Seen());
    return c;
  }

  site(way, kind, pc, at, width, value, block, moved) {
    const key = pc * 0x100000000 + at, t = this.on.now();
    let s = way.get(key);
    if (!s) {
      way.set(key, s = new Seen(value));
      Object.assign(s, { pc, at, block, count: 1 });
      if (this.code(pc).changes.rests(t, this.window, 2 * this.most)) this.change(kind, pc, at, width, value, null);
      return;
    }
    s.count++;
    const was = kind === STORE && this.fresh.has(at) ? this.fresh.get(at).value : s.value;      // what another instruction put there since
    s.value = value;
    if (was === value && !(moved && block)) return;
    const code = this.code(pc), had = s.had(value, t), calm = p => p.rests(t, this.window, this.most), fast = p => p.rests(t, this.window, 2 * this.most);
    let tell = calm(s.changes) & fast(code.changes);
    if (!tell && !had) tell = calm(s.news) & fast(code.news);
    if (tell) this.change(kind, pc, at, width, value, was); else this.fresh.delete(at);
  }

  change(kind, pc, at, width, value, was) {
    this.tell(kind, pc, at, width, value, was);
    if (kind !== STORE) return;
    if (this.fresh.size > 4096) this.fresh.clear();
    this.fresh.set(at, { was, value, users: new Set() });
  }

  tell(kind, pc, at, width, value, was) {
    if (this.events.length >= MOST_EVENTS) { this.lost++; return; }
    const key = pc ? this.callers(pc) : '';
    if (!this.paths.has(key)) this.paths.set(key, this.paths.size);
    this.events.push([this.on.now(), kind, pc, at, width, value, was, this.paths.get(key), this.active.at(-1) ?? 0]);
  }

  // where each caller goes on, innermost first; -1 and the instruction that was interrupted, where an interrupt came in between
  callers(pc) {
    const { on } = this, said = [];
    let at = pc, here = on.sp(), frame = on.fp(), back = on.ra();
    for (let n = 0; n < MOST_CALLERS; n++) {
      const r = this.row(at);
      if (!r) break;
      const cfa = (r[2] === this.fp ? frame : here) + r[3];
      if (r[5] !== NONE) frame = on.kept(cfa + r[5]);
      const to = r[4] === NONE ? back : on.back(cfa + r[4]), broken = on.broken(cfa, to);
      if (broken) {                             // an interrupt came in here
        [at, here, back] = broken;
        said.push(-1, at);
        continue;
      }
      if (to == null || to < 2) break;
      here = cfa; back = null;
      at = (to & ~1) - 2;                       // inside the call, not after it
      said.push(at);
    }
    return said.join();
  }

  row(at) {
    let a = 0, b = this.frames.length;
    while (a < b) { const m = (a + b) >> 1; if (this.frames[m][0] <= at) a = m + 1; else b = m; }
    return a > 0 && at < this.frames[a - 1][1] ? this.frames[a - 1] : null;
  }
}
